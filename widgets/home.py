"""Home screen: departure rows, favourite groups, sleep overlay."""

from datetime import datetime

from PyQt5.QtCore import Qt, pyqtSignal, QTimer
from PyQt5.QtWidgets import (
    QWidget, QFrame, QLabel, QVBoxLayout, QHBoxLayout, QPushButton,
)

from models import Favourite, Departure, normalize
from styles import Icons, set_state
from widgets.common import (
    make_header_bar, make_icon_button, make_icon_label, make_label,
    make_line_badge, make_scroll_list, make_status_bar, set_status_text,
)


FRENCH_DAYS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi",
               "samedi", "dimanche"]
FRENCH_MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin",
                 "juillet", "août", "septembre", "octobre", "novembre",
                 "décembre"]

STATUS_LABELS = {
    "onTime": "À l'heure",
    "delayed": "En retard",
    "early": "En avance",
    "cancelled": "",  # shown in place of the countdown instead
    "noReport": "",
    "arrived": "Arrivé",
}


def countdown(departure: Departure) -> tuple:
    """(text, style state) of a departure's countdown."""
    if departure.cancelled:
        # No countdown for a train that won't come: it would read as one to
        # catch.
        return "Annulé", "gone"
    if departure.eta_seconds <= 0:
        return "--", ""  # no time announced
    remaining = departure.remaining()
    if remaining < -30:
        return "Parti", "gone"
    if remaining < 60:
        return "< 1 min", "imminent"
    # Round to whole seconds first so timer jitter can't flip e.g. 480.0s
    # into "7 min" a tick early.
    return f"{int(round(remaining)) // 60} min", ""


def is_long_gone(departure: Departure) -> bool:
    """Whether to drop the row, instead of keeping "Parti" around until the
    next refresh."""
    timed = departure.eta_seconds > 0 or departure.cancelled
    return timed and departure.remaining() < -60


class DepartureRow(QWidget):
    """One departure: status (or destination), time, countdown. Reused from
    one refresh to the next."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.departure = None

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 0, 8, 0)
        layout.setSpacing(12)

        self.dest_label = make_label("", "destinationLabel")
        layout.addWidget(self.dest_label)
        self.status_label = make_label("", "departureStatus")
        layout.addWidget(self.status_label)
        layout.addStretch()
        self.clock_label = make_label("", "clockLabel")
        layout.addWidget(self.clock_label)
        self.countdown_label = make_label("", "countdownLabel")
        self.countdown_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.countdown_label.setMinimumWidth(116)
        layout.addWidget(self.countdown_label)

    def show_departure(self, departure: Departure, header_destination: str):
        self.departure = departure
        # Nearly always what the group's header already says
        same = normalize(departure.destination) == normalize(header_destination)
        self.dest_label.setText(departure.destination)
        self.dest_label.setVisible(not same)
        font = self.dest_label.font()
        font.setStrikeOut(departure.cancelled)
        self.dest_label.setFont(font)
        self.status_label.setText(
            "À l'arrêt" if departure.vehicle_at_stop
            else STATUS_LABELS.get(departure.departure_status, departure.departure_status))
        self.clock_label.setText(self._clock_time(departure.expected_iso))
        self.update_countdown()

    @staticmethod
    def _clock_time(iso: str) -> str:
        try:
            when = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        except ValueError:
            return ""
        return when.astimezone().strftime("%H:%M")

    def update_countdown(self):
        text, state = countdown(self.departure)
        self.countdown_label.setText(text)
        set_state(self.countdown_label, state)
        self.setVisible(not is_long_gone(self.departure))


class FavouriteGroup(QFrame):
    """One favourite: what it is, its next departures, and edit controls."""

    delete_requested = pyqtSignal(object)  # emits the Favourite
    move_requested = pyqtSignal(object, int)  # Favourite, -1 (up) / +1 (down)

    EDIT_BUTTON_PX = 44  # the size of a fingertip

    def __init__(self, favourite: Favourite, parent=None):
        super().__init__(parent)
        self.setObjectName("favouriteGroup")
        self.favourite = favourite
        self.rows = []  # [DepartureRow], kept for reuse; the extra ones hidden
        self._departures = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 8)
        layout.setSpacing(6)

        header = QHBoxLayout()
        header.setSpacing(10)
        self.badge = make_line_badge(
            favourite.line_name, favourite.line_color, favourite.line_text_color,
            width=60, font_px=16, padding_px=2)
        header.addWidget(self.badge, alignment=Qt.AlignVCenter)
        direction = favourite.destination_name or favourite.direction_label
        self.header_label = make_label(
            f"{favourite.stop_name}  →  {direction}" if direction else favourite.stop_name,
            "groupHeader")
        # Long names are cut rather than pushing the buttons off the screen
        self.header_label.setMinimumWidth(1)
        header.addWidget(self.header_label, stretch=1)

        self.up_btn = self._edit_button(
            Icons.ARROW_UP, "moveBtn", lambda: self.move_requested.emit(favourite, -1))
        self.down_btn = self._edit_button(
            Icons.ARROW_DOWN, "moveBtn", lambda: self.move_requested.emit(favourite, 1))
        self.delete_btn = self._edit_button(
            Icons.CLOSE, "deleteBtn", lambda: self.delete_requested.emit(favourite))
        header.addWidget(self.up_btn)
        header.addWidget(self.down_btn)
        header.addSpacing(16)  # deleting must not be a near miss of moving
        header.addWidget(self.delete_btn)
        layout.addLayout(header)

        # Last refresh of this stop failed: the rows below are from an
        # earlier fetch and may miss newly announced trains or delays.
        self.stale_label = make_label("Données non actualisées", "staleLabel")
        layout.addWidget(self.stale_label)
        self.traffic_label = make_label("", "trafficLabel")
        self.traffic_label.setWordWrap(True)
        layout.addWidget(self.traffic_label)
        self.message_label = make_label("", "noDepartureLabel")
        layout.addWidget(self.message_label)

    def _edit_button(self, icon, name, on_click) -> QPushButton:
        btn = make_icon_button(icon, name, 24, on_click)
        btn.setFixedSize(self.EDIT_BUTTON_PX, self.EDIT_BUTTON_PX)
        btn.hide()
        return btn

    def show_departures(self, departures, stale: bool = False, traffic: tuple = ()):
        """`departures` is None as long as none could be fetched."""
        self._departures = departures
        self.stale_label.setVisible(stale and departures is not None)
        self.traffic_label.setText("\n".join(f"⚠  {message}" for message in traffic))
        self.traffic_label.setVisible(bool(traffic))
        while len(self.rows) < len(departures or ()):
            row = DepartureRow(self)
            self.rows.append(row)
            self.layout().addWidget(row)
        for row in self.rows[len(departures or ()):]:
            row.departure = None
            row.hide()
        for row, departure in zip(self.rows, departures or ()):
            row.show_departure(departure, self.favourite.destination_name)
        self._update_message()

    def set_edit_mode(self, editing: bool, can_move_up: bool, can_move_down: bool):
        for btn in (self.up_btn, self.down_btn, self.delete_btn):
            btn.setVisible(editing)
        self.up_btn.setEnabled(can_move_up)
        self.down_btn.setEnabled(can_move_down)

    def update_countdowns(self):
        for row in self.rows:
            if row.departure:
                row.update_countdown()
        self._update_message()

    def _update_message(self):
        """Say so when there is no row to show, for lack of departures or
        because they have all left since the last refresh."""
        self.message_label.setText(
            "En attente des horaires..." if self._departures is None
            else "Aucun départ prévu")
        self.message_label.setVisible(all(row.isHidden() for row in self.rows))


class HomeScreen(QWidget):
    """Main display showing favourites and their departures."""

    add_requested = pyqtSignal()
    refresh_requested = pyqtSignal()
    settings_requested = pyqtSignal()
    heating_requested = pyqtSignal()
    delete_requested = pyqtSignal(object)  # Favourite
    move_requested = pyqtSignal(object, int)  # Favourite, -1 / +1
    undo_requested = pyqtSignal()

    UNDO_MS = 8000

    def __init__(self, parent=None):
        super().__init__(parent)
        self.edit_mode = False
        self.groups = []  # [FavouriteGroup], in display order
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # ── Header. Clock in place of a title: on a wall display the time is
        # what you check alongside the departures.
        header = make_header_bar(layout)
        self.header_clock = make_label("", "headerClock")
        header.addWidget(self.header_clock)
        header.addSpacing(10)
        self.header_date = make_label("", "headerDate")
        header.addWidget(self.header_date, stretch=1)
        self.update_clock()

        def button(icon, on_click):
            btn = make_icon_button(icon, "headerBtn", 26, on_click)
            header.addWidget(btn)
            return btn

        # Radiators: hidden unless there is a Home Assistant to talk to
        self.heating_btn = button(Icons.THERMOSTAT, self.heating_requested.emit)
        self.heating_btn.hide()
        self.refresh_btn = button(Icons.REFRESH, self.refresh_requested.emit)
        self.edit_btn = button(Icons.EDIT, lambda: self.set_edit_mode(not self.edit_mode))
        self.add_btn = button(Icons.ADD, self.add_requested.emit)
        self.settings_btn = button(Icons.SETTINGS, self.settings_requested.emit)

        # ── Favourites
        self.empty_label = make_label(
            "Aucun favori\nAppuyez sur + pour ajouter un arrêt", "emptyLabel")
        self.empty_label.hide()
        layout.addWidget(self.empty_label, stretch=1)
        self.scroll, self.scroll_layout = make_scroll_list(layout, spacing=0)

        # ── Undo bar, for a few seconds after a favourite is deleted
        self.undo_bar = QFrame()
        self.undo_bar.setObjectName("undoBar")
        undo_layout = QHBoxLayout(self.undo_bar)
        undo_layout.setContentsMargins(12, 4, 12, 4)
        self.undo_label = make_label("", "undoLabel")
        undo_layout.addWidget(self.undo_label, stretch=1)
        undo_btn = QPushButton("Annuler")
        undo_btn.setObjectName("undoBtn")
        undo_btn.clicked.connect(self._on_undo)
        undo_layout.addWidget(undo_btn)
        self.undo_bar.hide()
        layout.addWidget(self.undo_bar)
        self._undo_timer = QTimer(self)
        self._undo_timer.setSingleShot(True)
        self._undo_timer.setInterval(self.UNDO_MS)
        self._undo_timer.timeout.connect(self.undo_bar.hide)

        # ── Status bar
        status, self.updated_label = make_status_bar(layout)
        self.next_refresh_label = make_label("", "statusLabel")
        status.addWidget(self.next_refresh_label)

    def set_heating_available(self, available: bool):
        self.heating_btn.setVisible(available)

    # ── Edit mode ──

    def set_edit_mode(self, editing: bool):
        self.edit_mode = editing
        set_state(self.edit_btn, "active" if editing else "")
        self._update_edit_controls()

    def _update_edit_controls(self):
        last = len(self.groups) - 1
        for i, group in enumerate(self.groups):
            group.set_edit_mode(self.edit_mode, can_move_up=i > 0, can_move_down=i < last)

    def offer_undo(self, favourite: Favourite):
        self.undo_label.setText(f"« {favourite.stop_name} » supprimé")
        self.undo_bar.show()
        self._undo_timer.start()

    def _on_undo(self):
        self._undo_timer.stop()
        self.undo_bar.hide()
        self.undo_requested.emit()

    # ── Departures ──

    def show_favourites(self, favourites, departures, stale_keys=(), traffic=None):
        """Show each favourite with its departures ({fav.key: [Departure]}).

        Groups are updated in place: replacing them would pull the list out
        from under a finger scrolling it.
        """
        existing = {group.favourite.key: group for group in self.groups}
        groups = [existing.pop(fav.key, None) or self._make_group(fav) for fav in favourites]
        for group in existing.values():
            self.scroll_layout.removeWidget(group)
            group.hide()
            group.deleteLater()
        if groups != self.groups:
            for i, group in enumerate(groups):
                self.scroll_layout.insertWidget(i, group)
            self.groups = groups
        self._update_edit_controls()

        for group in groups:
            fav = group.favourite
            group.show_departures(departures.get(fav.key),  # None = not fetched yet
                                  stale=fav.key in stale_keys,
                                  traffic=(traffic or {}).get(fav.line_id, ()))
        self.empty_label.setVisible(not groups)
        self.scroll.setVisible(bool(groups))

    def _make_group(self, favourite: Favourite) -> FavouriteGroup:
        group = FavouriteGroup(favourite)
        group.delete_requested.connect(self.delete_requested)
        group.move_requested.connect(self.move_requested)
        return group

    def update_countdowns(self):
        """Called every second to update all departure countdowns."""
        self.update_clock()
        for group in self.groups:
            group.update_countdowns()

    def update_clock(self, now: datetime = None):
        now = now or datetime.now()
        self.header_clock.setText(now.strftime("%H:%M"))
        # Spelled out by hand: the Pi image has no French locale installed.
        day = "1er" if now.day == 1 else now.day
        self.header_date.setText(
            f"{FRENCH_DAYS[now.weekday()]} {day} {FRENCH_MONTHS[now.month - 1]}")

    def set_status(self, text: str, error: bool = False):
        set_status_text(self.updated_label, text, error)

    def set_next_refresh(self, text: str):
        self.next_refresh_label.setText(text)


class SleepOverlay(QWidget):
    """Full-screen overlay shown when the kiosk is asleep."""

    tapped = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        # Plain QWidgets don't paint stylesheet backgrounds without this —
        # the screen underneath would show through around the labels.
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet("background-color: black;")
        self.setCursor(Qt.BlankCursor)
        self.hide()

        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignCenter)
        layout.setSpacing(16)

        moon = make_icon_label(Icons.MOON, 72)
        moon.setAlignment(Qt.AlignCenter)
        moon.setStyleSheet(moon.styleSheet() + "color: #30363d;")
        layout.addWidget(moon)

        hint = QLabel("Appuyez pour activer")
        hint.setAlignment(Qt.AlignCenter)
        hint.setStyleSheet("color: #484f58; font-size: 28px;")
        layout.addWidget(hint)

    def mousePressEvent(self, event):
        self.tapped.emit()
