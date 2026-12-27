"""PyQt5 Touchscreen Departure Display for Ile-de-France public transport.

Entry point: the main window ties together the screens (widgets/), the live
data (live.py), sleep mode (sleep.py) and the saved favourites and settings.
"""

import logging
import logging.handlers
import os
import platform
import socket
import sys
from functools import partial

from PyQt5.QtCore import Qt, QTimer, QEvent
from PyQt5.QtWidgets import QApplication, QMainWindow, QStackedWidget, QLineEdit

import ha
from idfm import set_api_token
from live import LiveData
from models import (
    APP_DIR, Favourite, load_favourites, save_favourites,
    load_settings, save_settings, save_api_token,
)
from sleep import SleepController
from styles import set_theme, load_icon_font
from tasks import TaskRunner
from widgets import (
    HomeScreen, SearchScreen, SettingsScreen, HeatingScreen, SleepOverlay,
    VirtualKeyboard,
)

WINDOW_WIDTH = 800
WINDOW_HEIGHT = 480
KEYBOARD_HEIGHT = 220
TICK_MS = 1000  # countdowns, idle time
HEARTBEAT_MS = 30 * 1000  # systemd watchdog ping + slow checks
HEATING_REFRESH_MS = 20 * 1000  # only while the heating screen is showing
# After a command, a battery valve takes a few seconds to apply and report
# it: look again once it most likely has.
HEATING_CONFIRM_MS = 3 * 1000
# Left alone on another screen, go back to the departures (the only one that
# goes to sleep). Longer than on the heating one: typing an API key takes a
# while.
HEATING_IDLE_RETURN_S = 120
IDLE_RETURN_S = 5 * 60

log = logging.getLogger("departs.main")


def sd_notify(message: str) -> None:
    """Send a message to the systemd notify socket, if one exists."""
    addr = os.environ.get("NOTIFY_SOCKET")
    if not addr:
        return
    try:
        if addr.startswith("@"):  # abstract namespace socket
            addr = "\0" + addr[1:]
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.sendto(message.encode(), addr)
    except OSError:
        pass


def setup_logging() -> None:
    """Log to a small rotating file next to the app, plus stderr."""
    log_path = os.path.join(APP_DIR, "app.log")
    root = logging.getLogger("departs")
    root.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        file_handler = logging.handlers.RotatingFileHandler(
            log_path, maxBytes=512 * 1024, backupCount=2, encoding="utf-8")
        file_handler.setFormatter(fmt)
        root.addHandler(file_handler)
    except OSError:
        pass  # read-only filesystem etc. — stderr still works
    stream = logging.StreamHandler()
    stream.setFormatter(fmt)
    root.addHandler(stream)


def log_uncaught(exc_type, exc, tb) -> None:
    """Uncaught exception, typically in a Qt slot: PyQt aborts the process
    on those. Leave a trace in app.log, then exit; systemd relaunches us."""
    log.critical("uncaught exception, restarting", exc_info=(exc_type, exc, tb))
    app = QApplication.instance()
    if app is not None:
        app.exit(1)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Prochains Departs")
        self.setFixedSize(WINDOW_WIDTH, WINDOW_HEIGHT)

        self.favourites = load_favourites()
        self._deleted = None  # (index, Favourite), for "undo"
        self._settings = load_settings()
        self.tasks = TaskRunner(self)
        self.live = LiveData(self.tasks.run, self.favourites, self)
        self.sleep = SleepController(self._settings, self)
        self._heating_running = False

        self._setup_ui()
        self._setup_timers()
        self.live.changed.connect(self._show_favourites)
        self.live.status.connect(self.home.set_status)
        self.sleep.fell_asleep.connect(self._on_sleep)
        self.sleep.woke_up.connect(self._on_wake)
        self._detect_kiosk()

        # Show current state immediately, then fetch data
        self._show_favourites()
        if self.favourites:
            self.home.set_status("Chargement...")
            QTimer.singleShot(500, self.live.refresh)
            QTimer.singleShot(1500, self.live.refresh_traffic)

    def _setup_ui(self):
        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)

        self.home = HomeScreen()
        self.home.add_requested.connect(self._show_search)
        self.home.refresh_requested.connect(lambda: self.live.refresh(force=True))
        self.home.settings_requested.connect(self._show_settings)
        self.home.heating_requested.connect(self._show_heating)
        self.home.delete_requested.connect(self._delete_favourite)
        self.home.undo_requested.connect(self._undo_delete)
        self.home.move_requested.connect(self._move_favourite)
        self.home.set_heating_available(ha.is_configured())

        self.search = SearchScreen(self.tasks.run)
        self.search.back_to_home.connect(self._show_home)
        self.search.favourite_added.connect(self._add_favourite)

        self.settings_screen = SettingsScreen(
            self.tasks.run,
            current_theme=self._settings.theme,
            current_sleep=self._settings.sleep_delay_minutes,
            current_dim=self._settings.evening_brightness,
        )
        self.settings_screen.back_to_home.connect(self._show_home)
        self.settings_screen.theme_changed.connect(self._on_theme_changed)
        self.settings_screen.sleep_delay_changed.connect(self._on_sleep_delay_changed)
        self.settings_screen.evening_brightness_changed.connect(
            self._on_evening_brightness_changed)
        self.settings_screen.api_token_saved.connect(self._on_api_token_saved)
        # Leave the time to read the message; systemd then relaunches us.
        self.settings_screen.update_installed.connect(
            lambda: QTimer.singleShot(1500, QApplication.instance().quit))

        self.heating = HeatingScreen()
        self.heating.back_to_home.connect(self._show_home)
        self.heating.refresh_requested.connect(self._refresh_heating)
        self.heating.temperature_requested.connect(
            lambda entity_id, target: self._send_heating(entity_id, None, target))
        self.heating.mode_requested.connect(self._send_heating)
        self.heating.history_requested.connect(self._fetch_heating_history)

        for screen in (self.home, self.search, self.settings_screen, self.heating):
            self.stack.addWidget(screen)

        # Overlays, on top of whatever screen is showing
        self.keyboard = VirtualKeyboard(self)
        self.sleep_overlay = SleepOverlay(self)
        self.sleep_overlay.tapped.connect(self.sleep.wake)

        app = QApplication.instance()
        app.focusChanged.connect(self._on_focus_changed)
        # Track touch activity app-wide for the sleep timer. Events accepted
        # by child widgets (buttons, list rows) never propagate up to this
        # window, so a plain event() override misses most interactions.
        app.installEventFilter(self)

    def _setup_timers(self):
        self.tick_timer = QTimer(self)
        self.tick_timer.setInterval(TICK_MS)
        self.tick_timer.timeout.connect(self._on_tick)
        self.tick_timer.start()

        # Never stopped, unlike the others, which pause during sleep
        self.heartbeat_timer = QTimer(self)
        self.heartbeat_timer.setInterval(HEARTBEAT_MS)
        self.heartbeat_timer.timeout.connect(self._on_heartbeat)
        self.heartbeat_timer.start()

        self.heating_timer = QTimer(self)
        self.heating_timer.setInterval(HEATING_REFRESH_MS)
        self.heating_timer.timeout.connect(self._refresh_heating)

    def _detect_kiosk(self):
        """Go fullscreen and hide cursor on Raspberry Pi."""
        arch = platform.machine().lower()
        if "arm" in arch or "aarch" in arch:
            self.showFullScreen()
            self.setCursor(Qt.BlankCursor)

    # ── Window events ────────────────────────────────────────────────────────

    def resizeEvent(self, event):
        """Keep overlays in place."""
        super().resizeEvent(event)
        self.sleep_overlay.setGeometry(self.rect())
        self.keyboard.setGeometry(0, self.height() - KEYBOARD_HEIGHT,
                                  self.width(), KEYBOARD_HEIGHT)

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.MouseButtonPress, QEvent.MouseMove,
                            QEvent.TouchBegin, QEvent.TouchUpdate):
            self.sleep.touched()
        return super().eventFilter(obj, event)

    def closeEvent(self, event):
        self.live.stop()
        for timer in (self.tick_timer, self.heartbeat_timer, self.heating_timer):
            timer.stop()
        self.tasks.shutdown()
        super().closeEvent(event)

    def _on_focus_changed(self, _old, new):
        """Show the virtual keyboard while a text field has the focus."""
        typing = isinstance(new, QLineEdit)
        if typing:
            self.keyboard.set_target(new)
            self.keyboard.raise_()
        self.keyboard.setVisible(typing)
        self.search.set_bottom_inset(KEYBOARD_HEIGHT if typing else 0)

    # ── Navigation ───────────────────────────────────────────────────────────

    def _show_home(self):
        self.heating_timer.stop()
        self.stack.setCurrentWidget(self.home)

    def _show_search(self):
        self.search.reset()
        self.stack.setCurrentWidget(self.search)

    def _show_settings(self):
        self.settings_screen.open()
        self.stack.setCurrentWidget(self.settings_screen)

    def _show_heating(self):
        self.heating.show_loading()
        self.stack.setCurrentWidget(self.heating)
        self.heating_timer.start()
        self._refresh_heating()

    # ── Favourites ───────────────────────────────────────────────────────────

    def _show_favourites(self):
        self.home.show_favourites(self.favourites, self.live.departures,
                                  self.live.stale_keys, self.live.traffic)

    def _favourites_changed(self):
        """After any change to self.favourites (a list shared with self.live)."""
        save_favourites(self.favourites)
        self._show_favourites()

    def _add_favourite(self, fav: Favourite):
        self._show_home()
        if any(existing.key == fav.key for existing in self.favourites):
            return
        self.favourites.append(fav)
        self._favourites_changed()
        self.live.refresh_all()

    def _delete_favourite(self, fav: Favourite):
        index = self.favourites.index(fav)
        self._deleted = (index, self.favourites.pop(index))
        self._favourites_changed()
        self.home.offer_undo(fav)

    def _undo_delete(self):
        index, fav = self._deleted
        if any(existing.key == fav.key for existing in self.favourites):
            return  # added again by hand meanwhile
        self.favourites.insert(index, fav)
        self._favourites_changed()

    def _move_favourite(self, fav: Favourite, delta: int):
        """Move a favourite up (-1) or down (+1) in the home list."""
        i = self.favourites.index(fav)
        j = i + delta
        if 0 <= j < len(self.favourites):
            self.favourites[i], self.favourites[j] = self.favourites[j], self.favourites[i]
            self._favourites_changed()

    # ── Regular checks ───────────────────────────────────────────────────────

    def _on_tick(self):
        """Every second, while awake."""
        self.home.update_countdowns()
        self.home.set_next_refresh(self.live.next_refresh_text())

        screen = self.stack.currentWidget()
        limit = HEATING_IDLE_RETURN_S if screen is self.heating else IDLE_RETURN_S
        if screen is not self.home and self.sleep.idle_seconds() > limit:
            self._show_home()
        self.sleep.sleep_if_idle(on_home=self.stack.currentWidget() is self.home)

    def _on_heartbeat(self):
        """Every 30 s, including during sleep."""
        sd_notify("WATCHDOG=1")
        if self.live.needs_restart():
            log.error("restarting app")
            QApplication.instance().exit(1)
        self.sleep.check_clock()

    # ── Sleep mode ───────────────────────────────────────────────────────────

    def _on_sleep(self):
        if self.stack.currentWidget() is self.heating:
            self._show_home()  # wake up on the departures, not the radiators
        self.home.set_edit_mode(False)
        self.live.set_asleep(True)
        self.tick_timer.stop()  # nothing to see under the overlay
        self.sleep_overlay.show()
        self.sleep_overlay.raise_()

    def _on_wake(self):
        self.tick_timer.start()
        # Update before revealing: departures that left while asleep drop
        # out, so nothing stale flashes on screen.
        self._on_tick()
        self.sleep_overlay.hide()
        self.live.set_asleep(False)

    # ── Settings ─────────────────────────────────────────────────────────────

    def _on_theme_changed(self, name: str):
        set_theme(name)
        self._settings.theme = name
        save_settings(self._settings)

    def _on_sleep_delay_changed(self, minutes: int):
        self._settings.sleep_delay_minutes = minutes
        save_settings(self._settings)

    def _on_evening_brightness_changed(self, percent: int):
        self._settings.evening_brightness = percent
        save_settings(self._settings)
        self.sleep.apply_brightness()

    def _on_api_token_saved(self, token: str):
        set_api_token(save_api_token(token))
        self.live.refresh_all()

    # ── Heating (Home Assistant) ─────────────────────────────────────────────

    def _refresh_heating(self):
        if self._heating_running or self.stack.currentWidget() is not self.heating:
            return
        self._heating_running = True
        self.tasks.run(ha.fetch_radiators, self._on_radiators)

    def _on_radiators(self, radiators, error):
        self._heating_running = False
        if error:
            status = getattr(error, "status", ha.ERROR)
            if status != ha.UNREACHABLE:
                log.warning("Home Assistant: %s (%s)", status, error)
            self.heating.show_error(status, str(error))
        else:
            self.heating.show_radiators(radiators)

    def _fetch_heating_history(self, subjects: dict, hours: int):
        def done(history, error):
            if error:
                log.warning("heating history: %s", error)
                self.heating.history.show_error(subjects, hours, "Historique indisponible")
            else:
                self.heating.history.show_history(subjects, hours, history)

        self.tasks.run(partial(ha.fetch_histories, subjects, hours), done)

    def _send_heating(self, entity_id: str, mode, temperature):
        def done(_result, error):
            if error:
                log.warning("command to %s failed: %s", entity_id, error)
            self.heating.on_command_result(entity_id, success=not error)
            QTimer.singleShot(HEATING_CONFIRM_MS, self._refresh_heating)

        self.tasks.run(partial(ha.send_command, entity_id, mode, temperature), done)


def main():
    setup_logging()
    sys.excepthook = log_uncaught
    log.info("app starting")
    app = QApplication(sys.argv)

    # Load icon font before creating any widgets
    load_icon_font()

    # Load and apply saved theme
    settings = load_settings()
    set_theme(settings.theme)

    window = MainWindow()
    window.show()

    sd_notify("READY=1")
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
