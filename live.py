"""Live data of the home screen: keeps departures and traffic info fresh."""

import logging
import time
from datetime import datetime
from functools import partial

from PyQt5.QtCore import QObject, QTimer, pyqtSignal

import idfm
from sleep import is_night

log = logging.getLogger("departs.live")

REFRESH_MS = 60 * 1000
# While asleep, keep fetching at a slower pace: departures are ready the
# instant the screen wakes, and the WiFi link never sits idle for hours
# (an idle link is what tends to be dead on wake-up).
SLEEP_REFRESH_MS = 5 * 60 * 1000
# After a fully failed fetch, retry quickly instead of waiting a whole
# refresh period — the first request after a quiet spell often fails once.
RETRY_DELAYS_S = (5, 10, 20, 40)
# A fetch still running after this long is considered stuck: a new one may
# start, and the stuck one's late results are ignored.
STALL_SECONDS = 90
TRAFFIC_REFRESH_MS = 5 * 60 * 1000  # disruptions change slowly
# No answer at all from the server for this long while awake: restart the
# app (systemd's Restart=always relaunches it) to shed any bad in-process
# state. A refused key or a spent quota is an answer: restarting won't help.
RESTART_AFTER_SECONDS = 15 * 60


class LiveData(QObject):
    """Departures and traffic info of the favourites, on their timers."""

    changed = pyqtSignal()
    status = pyqtSignal(str, bool)  # text, is an error

    def __init__(self, run_task, favourites: list, parent=None):
        """`run_task(work, on_done)`: see tasks.TaskRunner.run."""
        super().__init__(parent)
        self._run_task = run_task
        self.favourites = favourites
        self.departures = {}  # {fav.key: [Departure, ...]}
        # Favourites whose last refresh failed: their departures are from an
        # earlier one.
        self.stale_keys = set()
        self.traffic = {}  # {line_id: [text, ...]}

        self._asleep = False
        # Only the latest fetch may update the display; an older one
        # finishing late (slow network) must not overwrite it.
        self._generation = 0
        self._started_at = None  # monotonic; None when idle
        self._next_at = None  # monotonic
        self._failures = 0  # in a row
        self._last_answer = time.monotonic()
        self._traffic_running = False

        self.refresh_timer = QTimer(self)
        self.refresh_timer.setInterval(REFRESH_MS)
        self.refresh_timer.timeout.connect(self._auto_refresh)
        self.retry_timer = QTimer(self)
        self.retry_timer.setSingleShot(True)
        self.retry_timer.timeout.connect(self.refresh)
        self.traffic_timer = QTimer(self)
        self.traffic_timer.setInterval(TRAFFIC_REFRESH_MS)
        self.traffic_timer.timeout.connect(self.refresh_traffic)
        self.refresh_timer.start()
        self.traffic_timer.start()

    def stop(self):
        for timer in (self.refresh_timer, self.retry_timer, self.traffic_timer):
            timer.stop()

    def set_asleep(self, asleep: bool):
        """Slow down while the screen is off; catch up at once on waking."""
        self._asleep = asleep
        if asleep:
            self.retry_timer.stop()
            self.traffic_timer.stop()
            self.refresh_timer.start(SLEEP_REFRESH_MS)
        else:
            self.refresh_timer.setInterval(REFRESH_MS)
            self.traffic_timer.start()
            self.refresh_all()

    def refresh_all(self):
        self.refresh(force=True)
        self.refresh_traffic()

    # ── Departures ──

    def _auto_refresh(self):
        if not is_night():
            self.refresh()

    def refresh(self, force: bool = False):
        """Start a fetch. `force` supersedes one already running
        (user-initiated refreshes, new favourite, wake-up)."""
        if not self.favourites:
            self._next_at = None
            return
        # One at a time: on a slow network, stacking a new fetch every
        # minute only piles up threads.
        if self._started_at is not None and not force:
            running = time.monotonic() - self._started_at
            if running < STALL_SECONDS:
                return
            log.warning("departure fetch stuck for %.0fs, starting a new one", running)

        self.retry_timer.stop()
        self.refresh_timer.start()  # restart the period from this fetch
        self._started_at = time.monotonic()
        self._next_at = self._started_at + self.refresh_timer.interval() / 1000
        self._generation += 1
        self.status.emit("Mise à jour...", False)
        self._run_task(partial(idfm.fetch_departures, list(self.favourites)),
                       partial(self._on_departures, self._generation))

    def _on_departures(self, generation: int, update, error):
        if generation != self._generation:
            return  # superseded by a newer fetch
        self._started_at = None
        update = update or idfm.DepartureUpdate(error=str(error))
        self.departures.update(update.departures)
        self.stale_keys = {f.key for f in self.favourites if f.key not in update.departures}
        if update.server_answered:
            self._last_answer = time.monotonic()

        if update.error and not update.departures:
            # Every stop failed: show why, over the departures already known
            self._failures += 1
            self.status.emit(update.error, True)
            self._schedule_retry()
        else:
            if self._failures:
                log.info("departures back after %d failed refresh(es)", self._failures)
            self._failures = 0
            self.status.emit(f"Mis à jour à {datetime.now().strftime('%H:%M')}", False)
        self.changed.emit()

    def _schedule_retry(self):
        """Retry soon, backing off; after the last quick attempt the regular
        refresh timer takes over."""
        if self._asleep or is_night() or self._failures > len(RETRY_DELAYS_S):
            return
        delay = RETRY_DELAYS_S[self._failures - 1]
        self.retry_timer.start(delay * 1000)
        self._next_at = time.monotonic() + delay

    def next_refresh_text(self) -> str:
        if is_night():
            return "Pause nocturne"
        remaining = int(self._next_at - time.monotonic()) if self._next_at else 0
        return f"MàJ dans {remaining // 60}:{remaining % 60:02d}" if remaining > 0 else ""

    def needs_restart(self) -> bool:
        """Whether refreshes have stopped for so long that only a fresh
        process may help. (The network itself is looked after by
        network-watchdog.sh, see pi-system.sh.)"""
        if not self.favourites or self._asleep or is_night():
            # No refresh is expected: don't count this time as a failure.
            self._last_answer = time.monotonic()
            return False
        silence = time.monotonic() - self._last_answer
        if silence <= RESTART_AFTER_SECONDS:
            return False
        log.error("no answer from the server for %.0f min (%d failed attempts)",
                  silence / 60, self._failures)
        return True

    # ── Traffic info ──

    def refresh_traffic(self):
        if (not self.favourites or self._asleep or is_night() or self._traffic_running):
            return
        self._traffic_running = True
        self._run_task(partial(idfm.fetch_traffic, [f.line_id for f in self.favourites]),
                       self._on_traffic)

    def _on_traffic(self, traffic, _error):
        self._traffic_running = False
        self.traffic = {line: messages for line, messages in (traffic or {}).items()
                        if messages}
        self.changed.emit()
