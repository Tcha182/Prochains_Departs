"""Data classes, shared helpers, and JSON persistence for favourites."""

import json
import logging
import os
import time
import re
import unicodedata
from dataclasses import dataclass, asdict, field
from typing import Optional

log = logging.getLogger("departs.models")

APP_DIR = os.path.dirname(os.path.abspath(__file__))
FAVOURITES_PATH = os.path.join(APP_DIR, "favourites.json")
SETTINGS_PATH = os.path.join(APP_DIR, "settings.json")
ENV_PATH = os.path.join(APP_DIR, ".env")


def normalize(text: str) -> str:
    """Strip accents, collapse dashes/apostrophes/brackets to spaces, lowercase."""
    text = unicodedata.normalize("NFD", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    text = re.sub(r"[-'\u2018\u2019\s<>()]+", " ", text)
    return text.strip().lower()


# Words that don't tell two places apart: "Paris Gare de Lyon" and "Gare de
# Lyon <RER>" are the same station.
_FILLER_WORDS = {"gare", "rer", "metro", "tram", "tramway", "tgv",
                 "a", "au", "aux", "d", "de", "des", "du", "en", "et",
                 "l", "la", "le", "les", "sous", "sur"}


def _place_words(name: str) -> list:
    words = normalize(re.sub(r"\([^)]*\)", " ", name)).split() or normalize(name).split()
    if len(words) > 1 and words[0] == "paris":
        words = words[1:]
    return [w for w in words if w not in _FILLER_WORDS] or words


def is_same_place(a: str, b: str) -> bool:
    """Whether two stop names refer to the same place. One name merely
    containing the other is not enough: a stop called "Mairie" is not
    "Mairie de Montreuil"."""
    words = _place_words(a)
    return bool(words) and words == _place_words(b)


class UserError(Exception):
    """A failure whose message is meant to be shown on the screen."""


@dataclass
class Favourite:
    stop_area_id: str
    stop_name: str
    line_id: str
    line_name: str
    line_color: str = "FFFFFF"
    line_text_color: str = "000000"
    direction: str = ""
    destination_name: str = ""
    # What the header shows when following a whole direction rather than one
    # destination, e.g. "Robinson, Saint-Rémy".
    direction_label: str = ""

    @property
    def key(self) -> str:
        """Identity of this favourite, shared by the departure map, the
        duplicate check and deletion. The destination is part of it: on a
        branching line (RER B, metro 13...) both branches often share one
        DirectionRef, so stop+line+direction alone made them collide."""
        return (f"{self.stop_area_id}_{self.line_id}_{self.direction}"
                f"_{self.destination_name}")


@dataclass
class Departure:
    line_name: str
    destination: str
    expected_iso: str
    departure_status: str = ""
    vehicle_at_stop: bool = False
    direction_ref: str = ""
    # time.monotonic() at the fetch, and the wait from then. Not wall-clock:
    # the Pi has no RTC, and its clock can jump by hours after boot.
    fetched_at: float = 0.0
    eta_seconds: float = 0.0

    @property
    def cancelled(self) -> bool:
        return self.departure_status == "cancelled"

    def remaining(self) -> float:
        """Seconds left before it leaves (negative once gone)."""
        return self.eta_seconds - (time.monotonic() - self.fetched_at)


@dataclass
class LineAtStop:
    line_id: str
    line_name: str
    mode: str = ""
    line_color: str = "FFFFFF"
    line_text_color: str = "000000"
    long_name: str = ""
    network: str = ""


@dataclass
class StopOnLine:
    stop_name: str
    stop_id: str = ""


@dataclass
class StopAreaMatch:
    """A stop found by name search, with the lines serving it."""
    stop_name: str
    town: str = ""
    routes: dict = field(default_factory=dict)  # {line_id: stop_id}


@dataclass
class Radiator:
    """A thermostat (Home Assistant `climate` entity), e.g. a radiator valve."""
    entity_id: str
    name: str
    available: bool = True
    mode: str = ""                 # HA hvac mode: "heat", "auto", "off"...
    modes: list = field(default_factory=list)  # modes the device supports
    current_temp: Optional[float] = None
    target_temp: Optional[float] = None
    min_temp: float = 5.0
    max_temp: float = 30.0
    step: float = 0.5
    heating: bool = False          # valve open right now
    room: str = ""                 # Home Assistant area, "" if none


@dataclass
class HeatingPoint:
    """What a radiator (or a room) was doing from a given time on."""
    time: float  # epoch seconds
    temperature: Optional[float] = None
    target: Optional[float] = None
    heating: bool = False


def write_atomic(path: str, text: str, mode: int = 0o666) -> None:
    """Replace a file in one step, so a power cut leaves the old content or
    the new one. A full or read-only disk is logged, not raised: the app
    keeps running on what it has in memory."""
    tmp_path = path + ".tmp"
    try:
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except OSError:
        log.exception("could not save %s", os.path.basename(path))


def _set_aside_corrupt(path: str) -> None:
    """Keep an unreadable file instead of letting the next save overwrite it,
    so the favourites can still be recovered by hand."""
    backup = f"{path}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}"
    try:
        os.replace(path, backup)
        log.error("unreadable %s, kept as %s", os.path.basename(path), backup)
    except OSError:
        log.exception("could not set aside unreadable %s", path)


def load_favourites() -> list[Favourite]:
    """Load favourites from JSON file."""
    if not os.path.exists(FAVOURITES_PATH):
        return []
    try:
        with open(FAVOURITES_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        known = Favourite.__dataclass_fields__
        return [Favourite(**{k: v for k, v in item.items() if k in known})
                for item in data]
    except (json.JSONDecodeError, UnicodeDecodeError, TypeError,
            KeyError, AttributeError):
        _set_aside_corrupt(FAVOURITES_PATH)
        return []
    except OSError:  # unreadable right now (permissions, I/O): not corrupt
        return []


def save_favourites(favourites: list[Favourite]) -> None:
    """Save favourites to JSON file."""
    write_atomic(FAVOURITES_PATH, json.dumps(
        [asdict(fav) for fav in favourites], ensure_ascii=False, indent=2))


# ─── App Settings ─────────────────────────────────────────────────────────────

@dataclass
class AppSettings:
    theme: str = "dark"            # "dark" or "light"
    sleep_delay_minutes: int = 10  # 0 = disabled
    evening_brightness: int = 50   # % of full backlight in the evening; 100 = no dimming


def load_settings() -> AppSettings:
    """Load app settings from JSON file. Anything unreadable or invalid
    falls back to its default: a bad file must never stop the app."""
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return AppSettings()
    settings = AppSettings()
    if not isinstance(data, dict):
        return settings
    for name, default in asdict(settings).items():
        value = data.get(name)
        if type(value) is type(default):
            setattr(settings, name, value)
    if settings.theme not in ("dark", "light"):
        settings.theme = AppSettings.theme
    return settings


def save_settings(settings: AppSettings) -> None:
    """Save app settings to JSON file."""
    write_atomic(SETTINGS_PATH,
                  json.dumps(asdict(settings), ensure_ascii=False, indent=2))


def save_api_token(token: str) -> str:
    """Write the API token to .env, keeping its other lines (HA_URL...).
    Returns the token as saved."""
    token = "".join(token.split())  # a stray newline would corrupt the file
    try:
        with open(ENV_PATH, "r", encoding="utf-8", errors="replace") as f:
            others = [line for line in f.read().splitlines()
                      if not re.match(r"\s*(export\s+)?API_TOKEN\s*=", line)]
    except FileNotFoundError:
        others = []
    except OSError:
        log.exception("could not read .env, API token not saved")
        return token
    # Owner-only: the token is a secret (no-op on Windows).
    write_atomic(ENV_PATH, "\n".join([f"API_TOKEN={token}", *others]) + "\n", 0o600)
    return token
