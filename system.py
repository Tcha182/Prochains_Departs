"""The device itself: WiFi (nmcli), app updates (git), backlight (sysfs)."""

import functools
import glob
import logging
import os
import re
import subprocess

from models import APP_DIR, UserError

log = logging.getLogger("departs.system")


def _run(cmd: list, timeout: int, missing: str) -> subprocess.CompletedProcess:
    """Run a command. `missing` is the message when it isn't installed."""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              env={**os.environ, "LC_ALL": "C.UTF-8"})
    except subprocess.TimeoutExpired as e:
        raise UserError("Délai d'attente dépassé") from e
    except OSError as e:
        raise UserError(missing) from e


# ─── WiFi ────────────────────────────────────────────────────────────────────

NO_WIFI = "WiFi non disponible"


def _split_nmcli(line: str) -> list:
    """Split an `nmcli -t` line. Terse mode escapes ':' and '\\' inside
    values (SSIDs can contain both)."""
    return [re.sub(r"\\(.)", r"\1", p).strip() for p in re.split(r"(?<!\\):", line)]


def _wifi_list(fields: str, rescan: str, timeout: int) -> list:
    result = _run(["nmcli", "-t", "-f", fields, "device", "wifi", "list",
                   "--rescan", rescan], timeout, NO_WIFI)
    if result.returncode != 0:
        log.warning("nmcli failed (%d): %s", result.returncode, result.stderr.strip())
        raise UserError("Échec de la recherche WiFi")
    rows = [_split_nmcli(line) for line in result.stdout.splitlines()]
    return [row for row in rows if len(row) == len(fields.split(","))]


def current_wifi() -> str:
    """Name of the network in use, "" if none. No slow rescan."""
    rows = _wifi_list("IN-USE,SSID", "no", timeout=10)
    return next((ssid for in_use, ssid in rows if in_use == "*"), "")


def scan_wifi() -> list:
    """[{"ssid", "signal", "security", "in_use"}, ...]: the network in use,
    then the others by signal strength."""
    networks = {}
    for in_use, ssid, signal, security in _wifi_list(
            "IN-USE,SSID,SIGNAL,SECURITY", "yes", timeout=15):
        # A network with several access points is listed once for each:
        # keep the first (strongest), unless another is the one in use.
        if not ssid or (ssid in networks and in_use != "*"):
            continue
        networks[ssid] = {
            "ssid": ssid,
            "signal": int(signal) if signal.isdigit() else 0,
            "security": "" if security == "--" else security,
            "in_use": in_use == "*",
        }
    return sorted(networks.values(), key=lambda n: (-n["in_use"], -n["signal"]))


def connect_wifi(ssid: str, password: str = "") -> None:
    cmd = ["nmcli", "device", "wifi", "connect", ssid]
    if password:
        cmd += ["password", password]
    result = _run(cmd, 30, NO_WIFI)
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip()
        log.warning("WiFi connection failed: %s", detail)
        if "secrets were required" in detail.lower() or "wireless-security" in detail:
            raise UserError("Mot de passe refusé")
        raise UserError("Échec de la connexion")


# ─── App updates ─────────────────────────────────────────────────────────────

NO_GIT = "Git non disponible"


def _git(*args) -> str:
    result = _run(["git", "-C", APP_DIR, *args], 15, NO_GIT)
    return result.stdout.strip() if result.returncode == 0 else ""


def update_app() -> bool:
    """Pull the app's code; True if it changed. The caller then exits the
    process, and systemd (Restart=always) relaunches it on the new code."""
    before = _git("rev-parse", "HEAD")
    result = _run(["bash", os.path.join(APP_DIR, "update.sh"), "--code-only"], 150, NO_GIT)
    if result.returncode != 0:
        log.warning("app update failed: %s", result.stderr.strip() or result.stdout.strip())
        raise UserError("Erreur de mise à jour")
    after = _git("rev-parse", "HEAD")
    if after and after != before:
        log.info("app updated %s -> %s", before[:8], after[:8])
        return True
    return False


@functools.lru_cache(maxsize=1)
def app_version() -> str:
    """Short hash + date of the running code ("a1b2c3d 2026-09-25"), or ""."""
    try:
        return _git("log", "-1", "--format=%h %cs")
    except UserError:
        return ""


# ─── Backlight ───────────────────────────────────────────────────────────────

BACKLIGHTS = "/sys/class/backlight/*"


def set_backlight_power(on: bool) -> None:
    """Does nothing off the Pi, where there is no backlight."""
    for device in glob.glob(BACKLIGHTS):
        try:
            with open(os.path.join(device, "bl_power"), "w") as f:
                f.write("0" if on else "1")  # 0=on, 1=off in Linux sysfs
        except OSError as e:
            log.warning("could not switch backlight %s: %s", device, e)


def set_backlight_level(percent: int) -> None:
    for device in glob.glob(BACKLIGHTS):
        try:
            with open(os.path.join(device, "max_brightness")) as f:
                max_level = int(f.read().strip())
            level = max(1, round(max_level * percent / 100))
            with open(os.path.join(device, "brightness"), "w") as f:
                f.write(str(level))
            log.info("backlight set to %d%% (%d/%d)", percent, level, max_level)
        except (OSError, ValueError) as e:
            log.warning("could not set backlight on %s: %s", device, e)
