"""Keeps Home Assistant's heating history and dashboard in step with its valves.

Run by pi-system.sh, inside the Home Assistant container, with an access
token on stdin. It writes, in /config/packages/chauffage_vannes.yaml
(rechecked, and put back if refused):
- for every thermostat, the numeric sensors that give it long-term statistics;
- for every room (Home Assistant area), its temperature, humidity and
  heating time, taken from its room thermometers when it has some, else from
  its valves; and the same for the whole house.
Then it rebuilds the "Chauffage" dashboard: an overview of the rooms and the
house, then one view per room with its radiators one by one.

A dashboard edited by hand is left alone: the script only replaces what it
wrote itself. Pass --adopt to take over an existing one.
"""

import asyncio
import hashlib
import json
import os
import re
import sys
import unicodedata

CONFIG_DIR = "/config"
PACKAGE_PATH = f"{CONFIG_DIR}/packages/chauffage_vannes.yaml"
HASH_PATH = f"{CONFIG_DIR}/packages/.chauffage_dashboard.sha256"
DASHBOARD_URL = "suivi-chauffage"
HA_WS = "ws://127.0.0.1:8123/api/websocket"

OTHER_ROOM = "Autres"
# Outdoor temperature, added to the graphs if Home Assistant has it.
OUTDOOR = "sensor.meteo_temperature"


def slug(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", ascii_text.lower()).strip("_")


def sensor_prefix(entity_id: str) -> str:
    """radiateur_salon_escalier for climate.salon_escalier_thermostat."""
    name = entity_id.split(".", 1)[1]
    if name.endswith("_thermostat"):
        name = name[:-len("_thermostat")] or name
    return f"radiateur_{name}"


def list_valves(entities: list, devices: list, areas: list) -> list:
    """[{entity_id, name, room, prefix}] sorted by room, then name."""
    devices_by_id = {d["id"]: d for d in devices}
    area_names = {a["area_id"]: a["name"] for a in areas}
    valves = []
    for e in entities:
        entity_id = e["entity_id"]
        if not entity_id.startswith("climate.") or e.get("disabled_by"):
            continue
        device = devices_by_id.get(e.get("device_id")) or {}
        area = e.get("area_id") or device.get("area_id")
        valves.append({
            "entity_id": entity_id,
            "name": device.get("name_by_user") or device.get("name")
                    or e.get("name") or e.get("original_name") or entity_id,
            "room": area_names.get(area) or OTHER_ROOM,
            "prefix": sensor_prefix(entity_id),
        })
    valves.sort(key=lambda v: (v["room"] == OTHER_ROOM, v["room"].lower(),
                               v["name"].lower()))
    return valves


def handwritten_prefixes(valves: list, states: list, previous_package: str) -> set:
    """Valves whose sensors exist without coming from our last package: they
    are written by hand in configuration.yaml, and must not be made twice."""
    # "restored": only remembered by Home Assistant, nothing provides it now
    existing = {s["entity_id"] for s in states
                if not (s.get("attributes") or {}).get("restored")}
    return {v["prefix"] for v in valves
            if f"sensor.{v['prefix']}_temperature" in existing
            and f"unique_id: {v['prefix']}_temperature\n" not in previous_package}


# Sensors made by helpers (ours included), not by a device in a room.
DERIVED_PLATFORMS = {"template", "history_stats", "min_max", "statistics",
                     "utility_meter", "integration", "derivative", "filter",
                     "trend", "rest"}
ROOM_MEASURES = {"temperature": "°C", "humidity": "%"}


def list_room_sensors(entities: list, devices: list, areas: list,
                      states: list) -> dict:
    """{room: {"temperature": [entity_id], "humidity": [entity_id]}} for the
    thermometers placed in a room (not the valves' own readings)."""
    devices_by_id = {d["id"]: d for d in devices}
    area_names = {a["area_id"]: a["name"] for a in areas}
    valve_devices = {e.get("device_id") for e in entities
                     if e["entity_id"].startswith("climate.")}
    attrs = {s["entity_id"]: s.get("attributes") or {} for s in states}
    rooms = {}
    for e in entities:
        entity_id = e["entity_id"]
        a = attrs.get(entity_id, {})
        measure = a.get("device_class")
        if (not entity_id.startswith("sensor.") or e.get("disabled_by")
                or e.get("platform") in DERIVED_PLATFORMS
                or ROOM_MEASURES.get(measure) != a.get("unit_of_measurement")
                or (e.get("device_id") and e.get("device_id") in valve_devices)):
            continue
        device = devices_by_id.get(e.get("device_id")) or {}
        room = area_names.get(e.get("area_id") or device.get("area_id"))
        if room:
            rooms.setdefault(room, {"temperature": [], "humidity": []})[measure].append(entity_id)
    return rooms


def group_rooms(valves: list, room_sensors: dict) -> list:
    """[{room, slug, valves, temperature, humidity}] in the valves' order:
    the rooms with a radiator, and what measures each one."""
    rooms = {}
    for v in valves:
        rooms.setdefault(v["room"], []).append(v)
    result = []
    for room, members in rooms.items():
        sensors = room_sensors.get(room, {})
        result.append({
            "room": room,
            "slug": slug(room) or "piece",
            "valves": members,
            "temperature": sensors.get("temperature", []),
            "humidity": sensors.get("humidity", []),
        })
    return result


def _mean(values: list) -> str:
    """Template: mean of the values that are numbers, or nothing."""
    return ("{% set v = [" + ", ".join(values) + "] | select('is_number') "
            "| map('float') | list %}"
            "{{ (v | sum / v | count) | round(1) if v | count else none }}")


def _any_number(values: list) -> str:
    return ("{{ [" + ", ".join(values) + "] | select('is_number') "
            "| list | count > 0 }}")


def _any_heating(valves: list) -> str:
    actions = ", ".join(f"state_attr('{v['entity_id']}', 'hvac_action')" for v in valves)
    return "{{ [" + actions + "] | select('eq', 'heating') | list | count > 0 }}"


def _heating_history(name, unique_id, binary):
    return [
        "  - platform: history_stats",
        f"    name: {name}",
        f"    unique_id: {unique_id}",
        f"    entity_id: {binary}",
        '    state: "on"',
        "    type: time",
        '    start: "{{ today_at() }}"',
        '    end: "{{ now() }}"',
    ]


def room_entities(room: dict) -> dict:
    """Entity ids of a room's sensors. Home Assistant derives them from the
    names below, kept to plain ASCII so they are predictable."""
    p = f"piece_{room['slug']}"
    return {"temperature": f"sensor.{p}_temperature",
            "humidity": f"sensor.{p}_humidite" if room["humidity"] else None,
            "heating": f"binary_sensor.{p}_chauffe",
            "hours": f"sensor.{p}_chauffe_aujourd_hui"}


HOUSE_TEMPERATURE = "sensor.maison_temperature"
HOUSE_HUMIDITY = "sensor.maison_humidite"
HOUSE_DEMAND = "binary_sensor.chauffage_demande"
HOUSE_DEMAND_HOURS = "sensor.chauffage_demande_aujourd_hui"
HOUSE_RADIATOR_HOURS = "sensor.chauffage_radiateurs_aujourd_hui"


def _summary_yaml(valves: list, rooms: list):
    """(binary sensors, sensors, history) lines for the rooms and the house."""
    binary, sensors, history = [], [], []
    for room in rooms:
        ids = room_entities(room)
        label = "Piece " + room["slug"].replace("_", " ")
        if room["temperature"]:
            temps = [f"states('{e}')" for e in room["temperature"]]
        else:  # no thermometer: the valves' own readings
            temps = [f"state_attr('{v['entity_id']}', 'current_temperature')"
                     for v in room["valves"]]
        sensors += _sensor(f"piece_{room['slug']}", "temperature", f"{label} temperature",
                           _mean(temps), _any_number(temps), "°C", "temperature")
        if ids["humidity"]:
            hums = [f"states('{e}')" for e in room["humidity"]]
            sensors += _sensor(f"piece_{room['slug']}", "humidite", f"{label} humidite",
                               _mean(hums), _any_number(hums), "%", "humidity")
        binary += [
            f"      - name: {label} chauffe",
            f"        unique_id: piece_{room['slug']}_chauffe",
            f'        state: "{_any_heating(room["valves"])}"',
        ]
        history += _heating_history(f"{label} chauffe aujourd hui",
                                    f"piece_{room['slug']}_chauffe_aujourd_hui",
                                    ids["heating"])

    room_temps = [f"states('{room_entities(r)['temperature']}')" for r in rooms]
    sensors += _sensor("maison", "temperature", "Maison temperature",
                       _mean(room_temps), _any_number(room_temps), "°C", "temperature")
    room_hums = [f"states('{room_entities(r)['humidity']}')" for r in rooms
                 if room_entities(r)["humidity"]]
    if room_hums:
        sensors += _sensor("maison", "humidite", "Maison humidite",
                           _mean(room_hums), _any_number(room_hums), "%", "humidity")
    hours = [f"states('sensor.{v['prefix']}_chauffe_aujourd_hui')" for v in valves]
    sensors += _sensor(
        "chauffage", "radiateurs_aujourd_hui", "Chauffage radiateurs aujourd hui",
        "{{ [" + ", ".join(hours) + "] | select('is_number') | map('float') "
        "| sum | round(2) }}",
        _any_number(hours), "h", "duration")
    binary += [
        "      - name: Chauffage demande",
        "        unique_id: chauffage_demande",
        f'        state: "{_any_heating(valves)}"',
    ]
    history += _heating_history("Chauffage demande aujourd hui",
                                "chauffage_demande_aujourd_hui", HOUSE_DEMAND)
    return binary, sensors, history


def _sensor(prefix, suffix, label, attr_state, availability, unit, device_class):
    lines = [
        f"      - name: {label}",
        f"        unique_id: {prefix}_{suffix}",
        f'        unit_of_measurement: "{unit}"',
    ]
    if device_class:
        lines.append(f"        device_class: {device_class}")
    lines += [
        "        state_class: measurement",
        f'        state: "{attr_state}"',
        f'        availability: "{availability}"',
    ]
    return lines


def build_package(valves: list, room_sensors: dict = None,
                  handwritten: set = frozenset()) -> str:
    """YAML package: the sensors of the valves (but for the `handwritten`
    prefixes), then those of the rooms and the house."""
    new = [v for v in valves if v["prefix"] not in handwritten]
    head = ("# Generated by ha_sync.py (app repo): edits here are overwritten.\n"
            "# Numeric sensors so Home Assistant keeps statistics for each valve,\n"
            "# each room and the house.\n")
    if not valves:
        return head
    binary, sensors, history = [], [], []
    for v in new:
        eid, p = v["entity_id"], v["prefix"]
        label = "Radiateur " + p[len("radiateur_"):].replace("_", " ")
        binary += [
            f"      - name: {label} chauffe",
            f"        unique_id: {p}_chauffe",
            f"""        state: "{{{{ state_attr('{eid}', 'hvac_action') == 'heating' }}}}\"""",
            f"""        availability: "{{{{ has_value('{eid}') }}}}\"""",
        ]
        for suffix, word, attr in (("temperature", "temperature", "current_temperature"),
                                   ("consigne", "consigne", "temperature")):
            sensors += _sensor(
                p, suffix, f"{label} {word}",
                f"{{{{ state_attr('{eid}', '{attr}') }}}}",
                f"{{{{ state_attr('{eid}', '{attr}') is number }}}}",
                "°C", "temperature")
        sensors += _sensor(
            p, "part_de_chauffe", f"{label} part de chauffe",
            f"{{{{ 100 if is_state('binary_sensor.{p}_chauffe', 'on') else 0 }}}}",
            f"{{{{ has_value('binary_sensor.{p}_chauffe') }}}}",
            "%", None)
        history += _heating_history(f"{label} chauffe aujourd hui",
                                    f"{p}_chauffe_aujourd_hui",
                                    f"binary_sensor.{p}_chauffe")
    more = _summary_yaml(valves, group_rooms(valves, room_sensors or {}))
    binary, sensors, history = binary + more[0], sensors + more[1], history + more[2]
    return head + "\n".join([
        "template:", "  - binary_sensor:", *binary, "  - sensor:", *sensors,
        "", "sensor:", *history, "",
    ])


def _daily_temp(ids, title):
    return {"type": "statistics-graph", "title": title, "entities": ids,
            "period": "day", "days_to_show": 30,
            "stat_types": ["min", "mean", "max"], "chart_type": "line"}


def _daily_hours(ids, title):
    return {"type": "statistics-graph", "title": title, "entities": ids,
            "period": "day", "days_to_show": 30,
            "stat_types": ["max"], "chart_type": "bar"}


def _daily_mean(ids, title):
    return {"type": "statistics-graph", "title": title, "entities": ids,
            "period": "day", "days_to_show": 30,
            "stat_types": ["mean"], "chart_type": "line"}


def build_dashboard(valves: list, room_sensors: dict = None,
                    has_outdoor: bool = True) -> dict:
    rooms = group_rooms(valves, room_sensors or {})
    named = [(room_entities(r), r["room"]) for r in rooms]
    temps = [{"entity": ids["temperature"], "name": name} for ids, name in named]
    hums = [{"entity": ids["humidity"], "name": name} for ids, name in named
            if ids["humidity"]]
    outdoor = [{"entity": OUTDOOR, "name": "Extérieur"}] if has_outdoor else []

    glance = [{"entity": HOUSE_TEMPERATURE, "name": "Intérieur"}]
    if hums:
        glance.append({"entity": HOUSE_HUMIDITY, "name": "Humidité"})
    glance += [*outdoor, {"entity": HOUSE_DEMAND_HOURS, "name": "Chauffe aujourd'hui"}]
    overview = [
        {"type": "glance", "title": "Maison", "entities": glance},
        _daily_hours([{"entity": HOUSE_DEMAND_HOURS, "name": "Au moins un radiateur"},
                      {"entity": HOUSE_RADIATOR_HOURS, "name": "Tous les radiateurs (cumul)"}],
                     "Heures de chauffe par jour"),
        _daily_hours([{"entity": ids["hours"], "name": name} for ids, name in named],
                     "Heures de chauffe par pièce"),
        {"type": "history-graph", "title": "Température, 48 dernières heures",
         "hours_to_show": 48, "entities": temps + outdoor},
    ]
    if hums:
        overview.append({"type": "history-graph", "title": "Humidité, 48 dernières heures",
                         "hours_to_show": 48, "entities": hums})
    overview.append(_daily_mean(temps + outdoor, "Température moyenne par jour"))
    if hums:
        overview.append(_daily_mean(hums, "Humidité moyenne par jour"))

    views = [{"title": "Vue d'ensemble", "path": "ensemble",
              "icon": "mdi:home-thermometer", "cards": overview}]
    for room, (ids, _name) in zip(rooms, named, strict=True):
        room_lines = [{"entity": ids["temperature"], "name": "Température de la pièce"}]
        if ids["humidity"]:
            room_lines.append({"entity": ids["humidity"], "name": "Humidité"})
        cards = [{"type": "history-graph", "title": "La pièce, 48 dernières heures",
                  "hours_to_show": 48, "entities": room_lines + outdoor}]
        members = room["valves"]
        for v in members:
            p = v["prefix"]
            title = "" if len(members) == 1 else f" · {v['name']}"
            cards += [
                {"type": "thermostat", "entity": v["entity_id"], "name": v["name"]},
                {"type": "history-graph", "title": f"48 dernières heures{title}",
                 "hours_to_show": 48, "entities": [
                     {"entity": f"sensor.{p}_temperature", "name": "Température"},
                     {"entity": f"sensor.{p}_consigne", "name": "Consigne"},
                     *outdoor]},
                _daily_temp([f"sensor.{p}_temperature"], f"Température par jour{title}"),
                _daily_hours([f"sensor.{p}_chauffe_aujourd_hui"],
                             f"Heures de chauffe par jour{title}"),
            ]
        views.append({"title": room["room"], "path": room["slug"].replace("_", "-"),
                      "icon": "mdi:radiator", "cards": cards})
    return {"title": "Chauffage", "views": views}


def config_hash(config: dict) -> str:
    text = json.dumps(config, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def _write(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


async def _sync(token: str, adopt: bool) -> int:
    import aiohttp  # only there inside Home Assistant

    if "packages:" not in (_read(f"{CONFIG_DIR}/configuration.yaml") or ""):
        print("configuration.yaml has no packages: entry, nothing done")
        return 1
    timeout = aiohttp.ClientTimeout(total=45)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.ws_connect(HA_WS) as ws:
            await ws.receive_json()
            await ws.send_json({"type": "auth", "access_token": token})
            if (await ws.receive_json()).get("type") != "auth_ok":
                print("Home Assistant refused the token")
                return 2
            counter = 0

            async def call(**message):
                nonlocal counter
                counter += 1
                await ws.send_json({"id": counter, **message})
                while True:
                    reply = await ws.receive_json()
                    if reply.get("id") == counter:
                        return reply

            async def result(**message):
                reply = await call(**message)
                if not reply.get("success"):
                    raise RuntimeError(f"{message['type']}: {reply.get('error')}")
                return reply["result"]

            # Before that, sensors may be missing just for not being loaded yet
            if (await result(type="get_config")).get("state") != "RUNNING":
                print("Home Assistant is still starting, nothing done")
                return 1

            entities = await result(type="config/entity_registry/list")
            devices = await result(type="config/device_registry/list")
            areas = await result(type="config/area_registry/list")
            valves = list_valves(entities, devices, areas)
            states = await result(type="get_states")
            room_sensors = list_room_sensors(entities, devices, areas, states)

            previous = _read(PACKAGE_PATH)
            package = build_package(valves, room_sensors,
                                    handwritten_prefixes(valves, states, previous or ""))
            if package != previous:
                os.makedirs(os.path.dirname(PACKAGE_PATH), exist_ok=True)
                _write(PACKAGE_PATH, package)
                check_url = "http://127.0.0.1:8123/api/config/core/check_config"
                async with session.post(check_url, headers={
                        "Authorization": f"Bearer {token}"}) as resp:
                    check = await resp.json()
                if check.get("result") != "valid":
                    if previous is None:
                        os.remove(PACKAGE_PATH)
                    else:
                        _write(PACKAGE_PATH, previous)
                    print("generated sensors refused:", check.get("errors"))
                    return 3
                for domain in ("template", "history_stats"):
                    await call(type="call_service", domain=domain, service="reload")
                print("sensors updated")

            config = build_dashboard(valves, room_sensors, has_outdoor=any(
                s["entity_id"] == OUTDOOR for s in states))
            dashboards = await result(type="lovelace/dashboards/list")
            if not any(d.get("url_path") == DASHBOARD_URL for d in dashboards):
                await result(type="lovelace/dashboards/create", url_path=DASHBOARD_URL,
                             title="Chauffage", icon="mdi:radiator",
                             show_in_sidebar=True, require_admin=False, mode="storage")
                current = None
            else:
                reply = await call(type="lovelace/config", url_path=DASHBOARD_URL)
                current = reply.get("result") if reply.get("success") else None
            written = (_read(HASH_PATH) or "").strip()
            if current and not adopt and config_hash(current) != written:
                print("dashboard edited by hand, left alone")
                return 0
            if current != config:
                await result(type="lovelace/config/save", url_path=DASHBOARD_URL,
                             config=config)
                print("dashboard updated")
            _write(HASH_PATH, config_hash(config) + "\n")
            print("in sync:", ", ".join(f"{v['name']} ({v['room']})" for v in valves))
            print("room sensors:", room_sensors)
    return 0


def main() -> int:
    token = sys.stdin.readline().strip()
    if not token:
        print("no access token")
        return 2
    try:
        return asyncio.run(_sync(token, "--adopt" in sys.argv))
    except Exception as e:  # still starting, usually: the next run retries
        print(f"sync failed: {type(e).__name__}: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
