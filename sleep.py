"""When the screen sleeps, wakes, and dims."""

import logging
import time
from datetime import datetime

from PyQt5.QtCore import QObject, pyqtSignal

import system
from models import AppSettings

log = logging.getLogger("departs.sleep")

# At night departures aren't refreshed: the screen sleeps rather than show
# stale ones.
NIGHT_START_HOUR = 2
NIGHT_END_HOUR = 5
NIGHT_SLEEP_MINUTES = 2  # idle time before sleeping, at night
# In the evening the backlight is dimmed to the evening_brightness setting.
EVENING_START_HOUR = 21
EVENING_END_HOUR = 7


def is_night() -> bool:
    return NIGHT_START_HOUR <= datetime.now().hour < NIGHT_END_HOUR


def is_evening() -> bool:
    hour = datetime.now().hour
    return hour >= EVENING_START_HOUR or hour < EVENING_END_HOUR


class SleepController(QObject):
    """Tracks idle time, and drives the backlight accordingly."""

    fell_asleep = pyqtSignal()
    woke_up = pyqtSignal()

    def __init__(self, settings: AppSettings, parent=None):
        super().__init__(parent)
        self._settings = settings
        self.asleep = False
        self._until_morning = False  # sleeping only because it is night
        # Monotonic, not wall-clock: the Pi has no RTC, so NTP can jump the
        # clock by hours/days after boot.
        self._last_touch = time.monotonic()
        self._brightness = None  # last level applied, in %
        # A previous instance may have exited (update, crash) while asleep,
        # leaving the backlight off.
        system.set_backlight_power(True)
        self.apply_brightness()

    def touched(self):
        self._last_touch = time.monotonic()

    def idle_seconds(self) -> float:
        return time.monotonic() - self._last_touch

    def sleep_if_idle(self, on_home: bool):
        """Called every second. By day, only the home screen goes to sleep;
        at night any screen does, even if sleep is disabled."""
        minutes = self._settings.sleep_delay_minutes
        if is_night():
            minutes = min(minutes or NIGHT_SLEEP_MINUTES, NIGHT_SLEEP_MINUTES)
        elif not on_home:
            return
        if minutes > 0 and not self.asleep and self.idle_seconds() > minutes * 60:
            self.sleep()

    def check_clock(self):
        """Called regularly, asleep or not."""
        self.apply_brightness()
        # Users who disabled sleep expect an always-on display, so don't
        # require a tap once the night is over.
        if self.asleep and self._until_morning and not is_night():
            log.info("night over, waking display")
            self.wake()

    def sleep(self):
        log.info("entering sleep (night=%s)", is_night())
        self.asleep = True
        self._until_morning = is_night() and self._settings.sleep_delay_minutes == 0
        self.fell_asleep.emit()
        system.set_backlight_power(False)

    def wake(self):
        log.info("waking up")
        self.asleep = False
        self._until_morning = False
        self.touched()
        self.woke_up.emit()
        system.set_backlight_power(True)

    def apply_brightness(self):
        """Dim the backlight in the evening (a full-bright screen lights up
        a dark room). Only writes when the level changes."""
        percent = self._settings.evening_brightness if is_evening() else 100
        percent = max(5, min(100, percent))  # never black: that's sleep's job
        if percent != self._brightness:
            self._brightness = percent
            system.set_backlight_level(percent)
