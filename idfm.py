"""Ile-de-France Mobilités client: real-time departures and traffic info
(SIRI Lite, on PRIM), lines and stops (open data).

Plain blocking functions, run in the background by tasks.TaskRunner. They
raise IdfmError, whose message is meant for the screen.
"""

import logging
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime

import requests
from dotenv import load_dotenv

from models import (
    Departure, LineAtStop, StopAreaMatch, StopOnLine, UserError,
    is_same_place, normalize,
)

log = logging.getLogger("departs.idfm")

load_dotenv()
_api_token = os.getenv("API_TOKEN", "")

SIRI_URL = "https://prim.iledefrance-mobilites.fr/marketplace/stop-monitoring"
GENERAL_MESSAGE_URL = "https://prim.iledefrance-mobilites.fr/marketplace/general-message"
OPEN_DATA_URL = ("https://data.iledefrance-mobilites.fr/api/explore/v2.1"
                 "/catalog/datasets/{}/records")
STOPS_DATASET = "arrets"
STOP_LINES_DATASET = "arrets-lignes"
LINES_DATASET = "referentiel-des-lignes"

REQUEST_TIMEOUT = (6, 15)  # (connect, read) seconds
PAGE_SIZE = 100  # open data API maximum per request
MAX_DEPARTURES = 5  # per favourite


def get_api_token() -> str:
    return _api_token


def set_api_token(token: str) -> None:
    global _api_token
    _api_token = token


# ─── HTTP ────────────────────────────────────────────────────────────────────

class IdfmError(UserError):
    def __init__(self, message: str, status_code: int = None):
        super().__init__(message)
        self.status_code = status_code  # None: no answer from the server


def _error_message(e: requests.RequestException) -> str:
    """Short message for the status bar: str(e) is a connection-pool dump
    that doesn't fit the screen, and goes to the log instead."""
    if e.response is not None:
        if e.response.status_code in (401, 403):
            return "Clé API invalide - voir Paramètres"
        if e.response.status_code == 429:
            return "Erreur serveur: quota API dépassé"
        return f"Erreur serveur ({e.response.status_code})"
    if isinstance(e, requests.Timeout):  # before ConnectionError: ConnectTimeout is both
        return "Erreur réseau: délai dépassé"
    if isinstance(e, requests.ConnectionError):
        return "Pas de connexion réseau"
    return "Erreur réseau"


def _get_json(url: str, params: dict, headers: dict = None) -> dict:
    try:
        resp = requests.get(url, params=params, headers=headers, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        return resp.json()
    except requests.RequestException as e:
        log.warning("request failed: %s", e)
        status = e.response.status_code if e.response is not None else None
        raise IdfmError(_error_message(e), status) from e


# ─── Real time (SIRI Lite) ───────────────────────────────────────────────────

def _siri_get(url: str, params: dict) -> dict:
    return _get_json(url, params, headers={"apikey": _api_token})


def _stop_monitoring(stop_area_id: str, line_id: str) -> dict:
    return _siri_get(SIRI_URL, {
        "MonitoringRef": f"STIF:StopArea:SP:{stop_area_id}:",
        "LineRef": f"STIF:Line::{line_id}:",
    })


def _siri_visits(data: dict) -> list:
    try:
        delivery = data["Siri"]["ServiceDelivery"]["StopMonitoringDelivery"][0]
    except (KeyError, IndexError):
        return []
    return delivery.get("MonitoredStopVisit") or []


def _siri_value(node, default: str = "") -> str:
    """Text of a SIRI field, which comes as {"value": ...}, a list of those,
    a plain string, or null."""
    if isinstance(node, list):
        node = node[0] if node else None
    if isinstance(node, dict):
        node = node.get("value")
    return node if isinstance(node, str) and node else default


def _parse_iso_epoch(iso: str):
    """Parse an ISO timestamp to an epoch, or None."""
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError, AttributeError):
        return None


def _server_time(data: dict) -> float:
    """When the server answered, by its own clock: the Pi has no RTC, so its
    clock can be minutes off right after boot (before NTP)."""
    service = data.get("Siri", {}).get("ServiceDelivery", {})
    return _parse_iso_epoch(service.get("ResponseTimestamp")) or time.time()


@dataclass
class DepartureUpdate:
    """Outcome of a refresh. A favourite whose fetch failed is left out."""
    departures: dict = field(default_factory=dict)  # {fav.key: [Departure, ...]}
    error: str = ""
    server_answered: bool = False  # even to refuse the key: the network works


def fetch_departures(favourites: list) -> DepartureUpdate:
    """Next departures of every favourite. Those sharing a stop and a line
    share a request, and requests run in parallel so that one slow stop
    doesn't hold up the others."""
    groups = {}
    for fav in favourites:
        groups.setdefault((fav.stop_area_id, fav.line_id), []).append(fav)
    update = DepartureUpdate()
    if not groups:
        return update

    def fetch(group):
        (stop_area_id, line_id), favs = group
        try:
            departures = parse_departures(_stop_monitoring(stop_area_id, line_id))
            return {f.key: _departures_for(f, departures) for f in favs}, None
        except IdfmError as e:
            return {}, e
        except Exception as e:
            # One odd response must not cost the other stops their refresh.
            log.exception("bad departure data (stop %s, line %s)", stop_area_id, line_id)
            return {}, IdfmError(f"Erreur données: {e}", 200)

    with ThreadPoolExecutor(max_workers=min(4, len(groups))) as pool:
        for departures, error in pool.map(fetch, groups.items()):
            update.departures.update(departures)
            if error:
                update.error = str(error)
            if not error or error.status_code:
                update.server_answered = True
    return update


def parse_departures(data: dict) -> list:
    fetched_at = time.monotonic()
    now = _server_time(data)
    departures = []
    for visit in _siri_visits(data):
        journey = visit.get("MonitoredVehicleJourney") or {}
        call = journey.get("MonitoredCall") or {}
        expected = (call.get("ExpectedDepartureTime")
                    or call.get("ExpectedArrivalTime")
                    or call.get("AimedDepartureTime"))
        epoch = _parse_iso_epoch(expected)
        departures.append(Departure(
            line_name=_siri_value(journey.get("PublishedLineName")),
            destination=_siri_value(journey.get("DestinationName"), "?"),
            expected_iso=expected or "",
            departure_status=call.get("DepartureStatus") or "",
            vehicle_at_stop=bool(call.get("VehicleAtStop")),
            direction_ref=_siri_value(journey.get("DirectionRef")),
            fetched_at=fetched_at,
            eta_seconds=epoch - now if epoch is not None else 0.0,
        ))
    return departures


def _departures_for(fav, departures: list) -> list:
    """The departures a favourite asks for, soonest first."""
    def wanted(d):
        if d.eta_seconds < 0 or (fav.direction and d.direction_ref != fav.direction):
            return False
        if fav.destination_name:
            return fav.destination_name.lower() in d.destination.lower()
        # Vehicles ending their run here are arrivals, not departures.
        return not is_same_place(fav.stop_name, d.destination)

    # Departures without a time go last, not ahead of the next train
    matched = sorted(filter(wanted, departures),
                     key=lambda d: (not d.expected_iso, d.eta_seconds))
    return matched[:MAX_DEPARTURES]


# ─── Traffic info ────────────────────────────────────────────────────────────

MAX_TRAFFIC_MESSAGES = 2  # per line
MAX_TRAFFIC_CHARS = 160


def fetch_traffic(line_ids: list) -> dict:
    """{line_id: [text, ...]}: current disruptions of each line.

    A line whose fetch failed is left out, so an outdated disruption never
    stays on screen. Needs PRIM's "info trafic" API enabled for the key:
    when it isn't (401/403) the feature just stays silent.
    """
    results = {}
    for line_id in dict.fromkeys(line_ids):  # unique, ordered
        try:
            results[line_id] = parse_traffic(
                _siri_get(GENERAL_MESSAGE_URL, {"LineRef": f"STIF:Line::{line_id}:"}))
        except IdfmError as e:
            log.info("traffic info unavailable for %s: %s", line_id, e)
        except (KeyError, ValueError, TypeError, AttributeError) as e:
            log.warning("bad traffic info for %s: %s", line_id, e)
    return results


def parse_traffic(data: dict) -> list:
    now = _server_time(data)
    messages = []
    service = data.get("Siri", {}).get("ServiceDelivery", {})
    for delivery in service.get("GeneralMessageDelivery") or []:
        for info in delivery.get("InfoMessage") or []:
            if _siri_value(info.get("InfoChannelRef"), "Perturbation") != "Perturbation":
                continue  # skip commercial / general information
            until = _parse_iso_epoch(info.get("ValidUntilTime"))
            if until is not None and until < now:
                continue
            text = _traffic_text(info.get("Content") or {})
            if text and text not in messages:
                messages.append(text)
    return messages[:MAX_TRAFFIC_MESSAGES]


def _traffic_text(content: dict) -> str:
    texts = {}
    for msg in content.get("Message") or []:
        texts.setdefault(msg.get("MessageType", ""), _siri_value(msg.get("MessageText")))
    text = texts.get("SHORT_MESSAGE") or next((t for t in texts.values() if t), "")
    text = " ".join(re.sub(r"<[^>]+>", " ", text).split())  # some carry HTML
    if len(text) > MAX_TRAFFIC_CHARS:
        text = text[:MAX_TRAFFIC_CHARS - 1].rstrip() + "…"
    return text


# ─── Open data (Opendatasoft Explore v2.1) ───────────────────────────────────

@dataclass
class SearchResults:
    items: list
    truncated: bool = False  # more matches exist than were fetched


def _quote(value: str) -> str:
    """ODSQL string literal, without the characters that could end it."""
    return '"' + value.replace('"', "").replace("\\", "") + '"'


def _records(dataset: str, max_pages: int = 1, **params):
    """(records, truncated) of a dataset, fetched page by page."""
    records = []
    for page in range(max_pages):
        data = _get_json(OPEN_DATA_URL.format(dataset), {
            **params, "limit": PAGE_SIZE, "offset": page * PAGE_SIZE})
        batch = data.get("results", [])
        records += batch
        if len(batch) < PAGE_SIZE:
            return records, False
    return records, data.get("total_count", len(records) + 1) > len(records)


def _search_records(dataset: str, text_field: str, query: str,
                    extra_where: str = "", **options):
    """Records whose `text_field` matches `query`.

    The API has several text filters, differing in what they match, so try
    them best first, moving on when one is rejected (400): suggest() matches
    word prefixes (ideal while typing), like matches whole words, and a bare
    string searches every field.
    """
    q = _quote(query)
    filters = [f"suggest({text_field}, {q})", f"{text_field} like {q}", q]
    for text_filter in filters:
        where = f"{text_filter} AND {extra_where}" if extra_where else text_filter
        try:
            return _records(dataset, where=where, **options)
        except IdfmError as e:
            if e.status_code != 400 or text_filter == filters[-1]:
                raise


def _natural_sort_key(text: str):
    """Sort key for natural ordering: '1' < '2' < '10' < 'T1' < 'T3a'."""
    return [int(c) if c.isdecimal() else c.lower() for c in re.split(r"(\d+)", text)]


def _lines(records: list) -> list:
    # `or` fallbacks: the API returns null for some lines
    lines = [LineAtStop(
        line_id=r.get("id_line") or "",
        line_name=r.get("shortname_line") or r.get("name_line") or "",
        mode=r.get("transportmode") or "",
        line_color=r.get("colourweb_hexa") or "FFFFFF",
        line_text_color=r.get("textcolourweb_hexa") or "000000",
        long_name=r.get("name_line") or "",
        network=r.get("networkname") or r.get("operatorname") or "",
    ) for r in records]
    return sorted(lines, key=lambda line: (_natural_sort_key(line.line_name), line.network))


def search_lines(query: str, mode: str) -> SearchResults:
    """Lines of a transport mode, by number or name ("" for all of them)."""
    where = f"transportmode={_quote(mode)}"
    # Sorted by the API: when there are too many, "1" comes before "100".
    order = {"order_by": "shortname_line"}
    if query:
        records, truncated = _search_records(
            LINES_DATASET, "shortname_line", query, extra_where=where, **order)
    else:
        records, truncated = _records(LINES_DATASET, where=where, **order)
    return SearchResults(_lines(records), truncated)


def lines_by_id(line_ids: list) -> list:
    """Name and colours of a set of lines."""
    chunk = 40  # keeps the OR-joined clause, so the URL, bounded
    records = []
    for i in range(0, len(line_ids), chunk):
        records += _records(LINES_DATASET, where=" OR ".join(
            f"id_line={_quote(lid)}" for lid in line_ids[i:i + chunk]))[0]
    return _lines(records)


def stops_on_line(line_id: str) -> list:
    """Every stop of a line, by name."""
    # Long bus lines have well over 100 stop records.
    records, _ = _records(STOP_LINES_DATASET, max_pages=10,
                          where=f"id={_quote('IDFM:' + line_id)}",
                          select="stop_name,stop_id")
    stops = {}  # name -> StopOnLine, first record wins
    for record in records:
        name = record.get("stop_name") or ""
        if name:
            stops.setdefault(name, StopOnLine(name, record.get("stop_id") or ""))
    return sorted(stops.values(), key=lambda s: s.stop_name)


def search_stops(query: str) -> SearchResults:
    """Stops by name, grouped by (stop name, town). There is one record per
    line and per platform, so a big hub alone can fill several pages."""
    records, truncated = _search_records(STOP_LINES_DATASET, "stop_name", query, max_pages=5)
    matches = {}  # (stop_name, town) -> StopAreaMatch
    for record in records:
        name = record.get("stop_name") or ""
        route_id = record.get("id") or ""  # "IDFM:C01371"
        if not name or not route_id:
            continue
        town = record.get("nom_commune") or ""
        match = matches.setdefault((name, town), StopAreaMatch(stop_name=name, town=town))
        match.routes.setdefault(route_id.split(":")[-1], record.get("stop_id") or "")
    # The stop called exactly what was typed first, then alphabetically
    wanted = normalize(query)
    items = sorted(matches.values(),
                   key=lambda m: (normalize(m.stop_name) != wanted, m.stop_name, m.town))
    return SearchResults(items, truncated)


def _resolve_stop(stop_id: str) -> tuple:
    """(stop_area_id, stop_name) of a stop, whose id comes in two formats:
    - bus:       IDFM:423181, to look up to get its area
    - train/RER: IDFM:monomodalStopPlace:43114, where the number is the area
    """
    number = stop_id.split(":")[-1]
    if "monomodalStopPlace" in stop_id:
        return number, ""
    records, _ = _records(STOPS_DATASET, where=f"arrid={_quote(number)}",
                          select="arrname,zdaid")
    area_id = str(records[0].get("zdaid") or "") if records else ""
    if not area_id:
        raise IdfmError("Arrêt introuvable")
    return area_id, records[0].get("arrname") or ""


def find_directions(stop_id: str, line_id: str) -> tuple:
    """(stop_area_id, stop_name, [(destination, direction_ref), ...]), from
    the departures currently announced at the stop."""
    stop_area_id, stop_name = _resolve_stop(stop_id)
    destinations = {}
    for d in parse_departures(_stop_monitoring(stop_area_id, line_id)):
        if d.destination != "?":
            destinations.setdefault(d.destination, d.direction_ref)
    return stop_area_id, stop_name, list(destinations.items())
