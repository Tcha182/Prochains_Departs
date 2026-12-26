"""History sensors and dashboard generated for Home Assistant."""

import pytest

import ha_sync


class TestHeatingSync:
    ENTITIES = [
        {"entity_id": "climate.entree_thermostat", "device_id": "d1"},
        {"entity_id": "climate.salon_escalier_thermostat", "device_id": "d2"},
        {"entity_id": "climate.garage_thermostat", "device_id": "d3"},
        {"entity_id": "climate.off", "device_id": "d3", "disabled_by": "user"},
        {"entity_id": "sensor.other", "device_id": "d1"},
    ]
    DEVICES = [
        {"id": "d1", "name": "TRVZB", "name_by_user": "Entrée", "area_id": "entree"},
        {"id": "d2", "name": "TRVZB", "name_by_user": "Salon (escalier)", "area_id": "salon"},
        {"id": "d3", "name": "Garage", "area_id": None},
    ]
    AREAS = [{"area_id": "entree", "name": "Entrée"}, {"area_id": "salon", "name": "Salon"}]

    def _valves(self):
        return ha_sync.list_valves(self.ENTITIES, self.DEVICES, self.AREAS)

    def test_valves_with_rooms_unplaced_last(self):
        assert [(v["name"], v["room"]) for v in self._valves()] == [
            ("Entrée", "Entrée"), ("Salon (escalier)", "Salon"), ("Garage", "Autres")]

    def test_sensor_names_follow_the_thermostat(self):
        assert self._valves()[0]["prefix"] == "radiateur_entree"
        assert self._valves()[1]["prefix"] == "radiateur_salon_escalier"

    def test_package_only_covers_new_valves_and_is_valid_yaml(self):
        yaml = pytest.importorskip("yaml")
        text = ha_sync.build_package(self._valves(), handwritten={"radiateur_entree"})
        data = yaml.safe_load(text)
        ids = [s["unique_id"] for s in data["template"][1]["sensor"]]
        assert "radiateur_salon_escalier_temperature" in ids
        assert not any(i.startswith("radiateur_entree") for i in ids)
        assert len([h for h in data["sensor"]
                    if h["unique_id"].startswith("radiateur_")]) == 2
        assert "climate.salon_escalier_thermostat" in text

    def test_dashboard_has_one_view_per_room(self):
        views = ha_sync.build_dashboard(self._valves())["views"]
        assert [v["path"] for v in views] == ["ensemble", "entree", "salon", "autres"]

    # A room thermometer, a valve's own sensor, one of our own sensors and
    # an outdoor sensor without a room: only the first is the room's.
    SENSOR_ENTITIES = ENTITIES + [
        {"entity_id": "sensor.thermo_salon_temperature", "device_id": "t1", "platform": "zha"},
        {"entity_id": "sensor.thermo_salon_humidite", "device_id": "t1", "platform": "zha"},
        {"entity_id": "sensor.entree_temperature", "device_id": "d1", "platform": "zha"},
        {"entity_id": "sensor.radiateur_salon_escalier_temperature", "platform": "template",
         "area_id": "salon"},
        {"entity_id": "sensor.meteo_humidite", "platform": "rest"},
    ]
    SENSOR_DEVICES = DEVICES + [{"id": "t1", "name": "SNZB-02P", "area_id": "salon"}]
    STATES = [
        {"entity_id": e, "attributes": {"device_class": c, "unit_of_measurement": u}}
        for e, c, u in [
            ("sensor.thermo_salon_temperature", "temperature", "°C"),
            ("sensor.thermo_salon_humidite", "humidity", "%"),
            ("sensor.entree_temperature", "temperature", "°C"),
            ("sensor.radiateur_salon_escalier_temperature", "temperature", "°C"),
            ("sensor.meteo_humidite", "humidity", "%")]]

    def _room_sensors(self):
        return ha_sync.list_room_sensors(self.SENSOR_ENTITIES, self.SENSOR_DEVICES,
                                         self.AREAS, self.STATES)

    def test_room_thermometers_found(self):
        assert self._room_sensors() == {"Salon": {
            "temperature": ["sensor.thermo_salon_temperature"],
            "humidity": ["sensor.thermo_salon_humidite"]}}

    def test_room_and_house_sensors_are_valid_yaml(self):
        yaml = pytest.importorskip("yaml")
        text = ha_sync.build_package(self._valves(), self._room_sensors(),
                                     handwritten={"radiateur_entree"})
        data = yaml.safe_load(text)
        sensors = {s["unique_id"]: s for s in data["template"][1]["sensor"]}
        # Salon: its thermometer. Entrée has none: its valve's reading.
        assert "thermo_salon_temperature" in sensors["piece_salon_temperature"]["state"]
        assert "climate.entree_thermostat" in sensors["piece_entree_temperature"]["state"]
        assert "piece_salon_humidite" in sensors
        assert "piece_entree_humidite" not in sensors
        assert {"maison_temperature", "maison_humidite",
                "chauffage_radiateurs_aujourd_hui"} <= set(sensors)
        binaries = {b["unique_id"] for b in data["template"][0]["binary_sensor"]}
        assert {"chauffage_demande", "piece_autres_chauffe"} <= binaries
        # every valve, both rooms + Autres, and the house
        assert len(data["sensor"]) == 2 + 3 + 1

    def test_entity_ids_follow_the_names(self):
        """Home Assistant names the entities after `name`: the dashboard
        must point at what it will create."""
        yaml = pytest.importorskip("yaml")
        data = yaml.safe_load(ha_sync.build_package(self._valves(), self._room_sensors()))
        names = [s["name"] for s in data["template"][1]["sensor"]] + [
            h["name"] for h in data["sensor"]]
        made = {"sensor." + ha_sync.slug(n) for n in names}
        made |= {"binary_sensor." + ha_sync.slug(b["name"])
                 for b in data["template"][0]["binary_sensor"]}
        config = ha_sync.build_dashboard(self._valves(), self._room_sensors())
        wanted = set()
        for view in config["views"]:
            for card in view["cards"]:
                for e in card.get("entities", []):
                    wanted.add(e["entity"] if isinstance(e, dict) else e)
        wanted.discard(ha_sync.OUTDOOR)
        # entrée's valve sensors live in configuration.yaml, not the package
        wanted = {w for w in wanted if "radiateur_entree" not in w}
        assert wanted <= made, wanted - made

    def test_overview_is_by_room(self):
        config = ha_sync.build_dashboard(self._valves(), self._room_sensors())
        overview = config["views"][0]["cards"]
        assert not any(c["type"] == "thermostat" for c in overview)
        by_room = next(c for c in overview if c["title"] == "Heures de chauffe par pièce")
        assert [e["name"] for e in by_room["entities"]] == ["Entrée", "Salon", "Autres"]
        assert any(c.get("title", "").startswith("Humidité") for c in overview)

    def test_handwritten_sensors_are_told_from_ours(self):
        valves = self._valves()
        ours = ha_sync.build_package(valves, handwritten={"radiateur_entree"})
        states = [{"entity_id": f"sensor.{v['prefix']}_temperature", "attributes": {}}
                  for v in valves]
        assert ha_sync.handwritten_prefixes(valves, states, ours) == {"radiateur_entree"}
        # First run: nothing is there yet
        assert ha_sync.handwritten_prefixes(valves, [], "") == set()
        # Merely remembered by Home Assistant, after the package was lost
        for state in states:
            state["attributes"]["restored"] = True
        assert ha_sync.handwritten_prefixes(valves, states, "") == set()

    def test_no_outdoor_sensor(self):
        assert ha_sync.OUTDOOR in str(ha_sync.build_dashboard(self._valves()))
        assert ha_sync.OUTDOOR not in str(
            ha_sync.build_dashboard(self._valves(), has_outdoor=False))
