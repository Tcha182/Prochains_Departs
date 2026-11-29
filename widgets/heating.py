"""Heating screen: the rooms (Home Assistant areas), each adjustable as a
whole, then one card per radiator (Home Assistant thermostat) in the chosen
room."""

import time
from datetime import datetime

from PyQt5.QtCore import Qt, pyqtSignal, QTimer
from PyQt5.QtWidgets import (
    QWidget, QFrame, QLabel, QVBoxLayout, QHBoxLayout, QPushButton,
)

import ha
from models import Radiator
from styles import THEME_COLORS, get_theme, Icons, icon_font
from widgets.common import make_touch_scroll_area


# Modes offered on the card, in tap order. "auto" is the valve following
# its own weekly programme; "heat" holds the temperature set here.
MODE_CYCLE = ("heat", "auto", "off")
MODE_LABELS = {"heat": "Manuel", "auto": "Programme", "off": "Arrêt"}


def format_temp(value: float) -> str:
    """21.5 -> "21,5" (French decimal comma)."""
    return f"{value:.1f}".replace(".", ",")


# Devices not placed in a Home Assistant area.
OTHER_ROOM = "Autres"


def room_of(radiator: Radiator) -> str:
    return radiator.room or OTHER_ROOM


def group_by_room(radiators: list) -> list:
    """[(room, [radiators])] sorted by name, devices without a room last."""
    rooms = {}
    for radiator in radiators:
        rooms.setdefault(room_of(radiator), []).append(radiator)
    return sorted(rooms.items(),
                  key=lambda item: (item[0] == OTHER_ROOM, item[0].lower()))


def room_summary(radiators: list) -> str:
    """One line for a room: mean temperature, heating, unreachable devices."""
    parts = []
    temps = [r.current_temp for r in radiators
             if r.available and r.current_temp is not None]
    if temps:
        parts.append(f"{format_temp(sum(temps) / len(temps))} °C")
    if len(radiators) > 1:
        parts.append(f"{len(radiators)} radiateurs")
    if any(r.available and r.heating and r.mode != "off" for r in radiators):
        parts.append("chauffe")
    unreachable = sum(not r.available for r in radiators)
    if unreachable:
        parts.append("injoignable" if len(radiators) == 1
                     else f"{unreachable} injoignable{'s' if unreachable > 1 else ''}")
    return "  ·  ".join(parts)


def build_controls(card: QFrame, layout: QHBoxLayout):
    """The mode button and −/+ target shared by room and radiator cards."""
    card.mode_btn = QPushButton("")
    card.mode_btn.setObjectName("radiatorModeBtn")
    layout.addWidget(card.mode_btn)

    card.minus_btn = QPushButton("−")
    card.minus_btn.setObjectName("tempBtn")
    layout.addWidget(card.minus_btn)

    card.target_label = QLabel("")
    card.target_label.setObjectName("radiatorTarget")
    card.target_label.setAlignment(Qt.AlignCenter)
    card.target_label.setFixedWidth(104)
    layout.addWidget(card.target_label)

    card.plus_btn = QPushButton("+")
    card.plus_btn.setObjectName("tempBtn")
    layout.addWidget(card.plus_btn)


def next_step(target: float, direction: int, step: float) -> float:
    """One −/+ tap, landing on a multiple of the step (19.3 + 0.5 -> 20.0,
    not 19.8)."""
    return round((target + direction * step) / step) * step


class RoomButton(QPushButton):
    """The tappable part of a room card: name and a one-line summary."""

    def __init__(self, room: str, parent=None):
        super().__init__(parent)
        self.setObjectName("roomBtn")
        self.room = room

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 8, 8)
        text = QVBoxLayout()
        text.setSpacing(2)
        self.name_label = QLabel(room)
        self.name_label.setObjectName("radiatorName")
        text.addWidget(self.name_label)
        self.info_label = QLabel("")
        self.info_label.setObjectName("radiatorInfo")
        text.addWidget(self.info_label)
        layout.addLayout(text, stretch=1)
        chevron = QLabel("›")
        chevron.setObjectName("roomChevron")
        layout.addWidget(chevron)
        # The whole row is the button.
        for label in (self.name_label, self.info_label, chevron):
            label.setAttribute(Qt.WA_TransparentForMouseEvents)

    def update_from(self, radiators: list):
        self.info_label.setText(room_summary(radiators))
        heating = any(r.available and r.heating and r.mode != "off"
                      for r in radiators)
        self.info_label.setStyleSheet(
            f"color: {THEME_COLORS[get_theme()]['heating_active']};"
            if heating else "")


class RadiatorCard(QFrame):
    """Name, measured temperature, mode and −/+ target for one radiator.

    Taps change the display at once; the command itself is only sent once
    the taps stop (SEND_DELAY_MS), so going from 19 to 21 is one command,
    not four. Until Home Assistant reports the new value (a battery valve
    takes a few seconds to pick it up), a refresh must not put the old one
    back on screen: local changes are held for HOLD_SECONDS.
    """

    temperature_requested = pyqtSignal(str, float)  # entity_id, target
    # entity_id, hvac mode, target to set along with it (float) or None
    mode_requested = pyqtSignal(str, str, object)

    SEND_DELAY_MS = 800
    HOLD_SECONDS = 20
    # Target offered when switching on a valve that never had one here.
    DEFAULT_TARGET = 19.0

    def __init__(self, radiator: Radiator, parent=None):
        super().__init__(parent)
        self.setObjectName("radiatorCard")
        self.radiator = radiator
        self._target = radiator.target_temp
        self._mode = radiator.mode
        # A valve switched off reports no target, and comes back from "off"
        # at its minimum (4 °C): keep the last real target to restore it.
        self._last_target = radiator.target_temp if radiator.mode != "off" else None
        self._hold_until = 0.0  # time.monotonic()

        self._temp_timer = QTimer(self)
        self._temp_timer.setSingleShot(True)
        self._temp_timer.setInterval(self.SEND_DELAY_MS)
        self._temp_timer.timeout.connect(self._send_temperature)
        self._mode_timer = QTimer(self)
        self._mode_timer.setSingleShot(True)
        self._mode_timer.setInterval(self.SEND_DELAY_MS)
        self._mode_timer.timeout.connect(self._send_mode)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 10, 10, 10)
        layout.setSpacing(10)

        left = QVBoxLayout()
        left.setSpacing(2)
        self.name_label = QLabel("")
        self.name_label.setObjectName("radiatorName")
        left.addWidget(self.name_label)
        self.info_label = QLabel("")
        self.info_label.setObjectName("radiatorInfo")
        left.addWidget(self.info_label)
        layout.addLayout(left, stretch=1)

        build_controls(self, layout)
        self.mode_btn.clicked.connect(self._cycle_mode)
        self.minus_btn.clicked.connect(lambda: self._step(-1))
        self.plus_btn.clicked.connect(lambda: self._step(1))

        self._render()

    # ── State from Home Assistant ──

    def update_from(self, radiator: Radiator):
        self.radiator = radiator
        holding = time.monotonic() < self._hold_until
        caught_up = (radiator.target_temp == self._target
                     and radiator.mode == self._mode)
        if not holding or caught_up:
            self._hold_until = 0.0
            self._target = radiator.target_temp
            self._mode = radiator.mode
            if self._mode != "off" and self._target is not None:
                self._last_target = self._target
        self._render()

    def release_hold(self):
        """A command failed: show Home Assistant's value at the next refresh."""
        self._hold_until = 0.0

    def _modes(self) -> list:
        return [m for m in MODE_CYCLE if m in self.radiator.modes]

    def _render(self):
        r = self.radiator
        self.name_label.setText(r.name)

        if not r.available:
            info = "Injoignable"
        else:
            parts = []
            if r.current_temp is not None:
                parts.append(f"{format_temp(r.current_temp)} °C dans la pièce")
            if r.heating and self._mode != "off":
                parts.append("chauffe")
            info = "  ·  ".join(parts)
        self.info_label.setText(info)
        heating_now = r.available and r.heating and self._mode != "off"
        self.info_label.setStyleSheet(
            f"color: {THEME_COLORS[get_theme()]['heating_active']};"
            if heating_now else "")

        self.mode_btn.setText(MODE_LABELS.get(self._mode, self._mode or "—"))
        self.mode_btn.setEnabled(r.available and len(self._modes()) > 1)

        adjustable = self.adjustable
        self.target_label.setText(
            f"{format_temp(self._target)}°" if adjustable else "—")
        self.target_label.setEnabled(adjustable)
        self.minus_btn.setEnabled(adjustable and self._target > r.min_temp)
        self.plus_btn.setEnabled(adjustable and self._target < r.max_temp)

    # ── What is on screen, including changes not confirmed yet ──

    @property
    def target(self):
        return self._target

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def adjustable(self) -> bool:
        return (self.radiator.available and self._mode != "off"
                and self._target is not None)

    # ── Touch actions ──

    def _step(self, direction: int):
        if self._target is not None:
            self.set_target(next_step(self._target, direction,
                                      self.radiator.step or 0.5))

    def set_target(self, target: float):
        r = self.radiator
        target = round(min(max(target, r.min_temp), r.max_temp), 2)
        if target == self._target:
            return
        self._target = target
        self._hold_until = time.monotonic() + self.HOLD_SECONDS
        self._render()
        self._temp_timer.start()

    def _cycle_mode(self):
        modes = self._modes()
        if len(modes) < 2:
            return
        i = modes.index(self._mode) if self._mode in modes else -1
        self.set_mode(modes[(i + 1) % len(modes)])

    def set_mode(self, mode: str):
        if (not self.radiator.available or mode == self._mode
                or mode not in self._modes()):
            return
        self._mode = mode
        if self._mode != "off" and self._target is None:
            # Show the target (and let it be adjusted) right away, instead
            # of waiting for the valve to report its own.
            r = self.radiator
            wanted = self._last_target if self._last_target is not None \
                else self.DEFAULT_TARGET
            self._target = min(max(wanted, r.min_temp), r.max_temp)
        self._hold_until = time.monotonic() + self.HOLD_SECONDS
        self._render()
        self._mode_timer.start()

    def _send_temperature(self):
        if self._target is not None and self._target != self.radiator.target_temp:
            self.temperature_requested.emit(self.radiator.entity_id, self._target)

    def _send_mode(self):
        # Cycling all the way round to the current mode sends nothing.
        if self._mode and self._mode != self.radiator.mode:
            # Coming back from "off" the valve picks its minimum: send the
            # target in the same command, after the mode.
            temperature = None
            if (self._mode == "heat" and self._target is not None
                    and self._target != self.radiator.target_temp):
                temperature = self._target
            self.mode_requested.emit(self.radiator.entity_id, self._mode,
                                     temperature)


class RoomCard(QFrame):
    """A room in the list: tap its name to see its radiators one by one, or
    set them all at once with the mode and −/+ buttons.

    It drives the RadiatorCards of the room, which send the commands and hold
    the changes until Home Assistant reports them. When the targets differ,
    the first tap brings them together: + on the highest, − on the lowest.
    """

    def __init__(self, room: str, parent=None):
        super().__init__(parent)
        self.setObjectName("radiatorCard")
        self.room = room
        self.members = []  # [RadiatorCard]

        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 2, 10, 2)
        layout.setSpacing(10)
        self.open_btn = RoomButton(room)
        layout.addWidget(self.open_btn, stretch=1)

        build_controls(self, layout)
        self.mode_btn.clicked.connect(self._cycle_mode)
        self.minus_btn.clicked.connect(lambda: self._step(-1))
        self.plus_btn.clicked.connect(lambda: self._step(1))

    def update_from(self, members: list):
        self.members = members
        self.open_btn.update_from([c.radiator for c in members])
        self.render()

    def _switchable(self) -> list:
        return [c for c in self.members
                if c.radiator.available and len(c._modes()) > 1]

    def _targets(self) -> list:
        return [c.target for c in self.members if c.adjustable]

    def render(self):
        modes = {c.mode for c in self._switchable()
                 or [c for c in self.members if c.radiator.available]}
        if len(modes) > 1:
            text = "Mixte"
        else:
            mode = next(iter(modes), "")
            text = MODE_LABELS.get(mode, mode or "—")
        self.mode_btn.setText(text)
        self.mode_btn.setEnabled(bool(self._switchable()))

        targets = self._targets()
        mixed = len(set(targets)) > 1
        if not targets:
            text = "—"
        elif mixed:
            # "14–18,5°": the range, in a size that fits.
            low, high = (format_temp(t).replace(",0", "")
                         for t in (min(targets), max(targets)))
            text = f"{low}–{high}°"
        else:
            text = f"{format_temp(targets[0])}°"
        self.target_label.setText(text)
        self.target_label.setStyleSheet("font-size: 21px;" if mixed else "")
        self.target_label.setEnabled(bool(targets))
        adjustable = [c for c in self.members if c.adjustable]
        self.minus_btn.setEnabled(mixed or any(
            c.target > c.radiator.min_temp for c in adjustable))
        self.plus_btn.setEnabled(mixed or any(
            c.target < c.radiator.max_temp for c in adjustable))

    def _step(self, direction: int):
        adjustable = [c for c in self.members if c.adjustable]
        if not adjustable:
            return
        targets = self._targets()
        target = max(targets) if direction > 0 else min(targets)
        if len(set(targets)) == 1:
            target = next_step(target, direction,
                               max(c.radiator.step or 0.5 for c in adjustable))
        for card in adjustable:
            card.set_target(target)
        self.render()

    def _cycle_mode(self):
        cards = self._switchable()
        modes = [m for m in MODE_CYCLE if any(m in c._modes() for c in cards)]
        if not modes:
            return
        current = {c.mode for c in cards}
        if len(current) > 1:
            mode = modes[0]  # bring them together
        else:
            mode = current.pop()
            i = modes.index(mode) if mode in modes else -1
            mode = modes[(i + 1) % len(modes)]
        for card in cards:
            card.set_mode(mode)
        self.render()


class HeatingScreen(QWidget):
    """Rooms, then the radiators of one room, or what is still to be set up
    in Home Assistant. With a single room, its radiators are shown directly."""

    back_to_home = pyqtSignal()
    refresh_requested = pyqtSignal()
    temperature_requested = pyqtSignal(str, float)
    mode_requested = pyqtSignal(str, str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cards = {}  # {entity_id: RadiatorCard}, in display order
        self.room_cards = {}  # {room: RoomCard}, in display order
        self._groups = []  # [(room, [Radiator])]
        self._room = None  # room being shown, None for the list of rooms
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        header = QFrame()
        header.setObjectName("headerBar")
        h_layout = QHBoxLayout(header)
        h_layout.setContentsMargins(12, 4, 12, 4)

        back_btn = QPushButton(Icons.BACK)
        back_btn.setObjectName("backBtn")
        back_btn.setFont(icon_font(22))
        back_btn.clicked.connect(self._on_back)
        h_layout.addWidget(back_btn)

        self.title_label = QLabel("Chauffage")
        self.title_label.setObjectName("headerTitle")
        h_layout.addWidget(self.title_label, stretch=1)

        refresh_btn = QPushButton(Icons.REFRESH)
        refresh_btn.setObjectName("headerBtn")
        refresh_btn.setFont(icon_font(20))
        refresh_btn.clicked.connect(self.refresh_requested.emit)
        h_layout.addWidget(refresh_btn)
        layout.addWidget(header)

        # Shown instead of the cards while there is nothing to control yet.
        self.message_label = QLabel("")
        self.message_label.setObjectName("heatingMessage")
        self.message_label.setAlignment(Qt.AlignCenter)
        self.message_label.setWordWrap(True)
        layout.addWidget(self.message_label, stretch=1)

        self.rooms_scroll = make_touch_scroll_area()
        self.rooms_content = QWidget()
        self.rooms_layout = QVBoxLayout(self.rooms_content)
        self.rooms_layout.setContentsMargins(0, 6, 0, 6)
        self.rooms_layout.setSpacing(6)
        self.rooms_layout.addStretch()
        self.rooms_scroll.setWidget(self.rooms_content)
        layout.addWidget(self.rooms_scroll, stretch=1)
        self.rooms_scroll.hide()

        self.scroll = make_touch_scroll_area()
        self.scroll_content = QWidget()
        self.scroll_layout = QVBoxLayout(self.scroll_content)
        self.scroll_layout.setContentsMargins(0, 6, 0, 6)
        self.scroll_layout.setSpacing(6)
        self.scroll_layout.addStretch()
        self.scroll.setWidget(self.scroll_content)
        layout.addWidget(self.scroll, stretch=1)
        self.scroll.hide()

        status_bar = QFrame()
        status_bar.setObjectName("statusBar")
        status_layout = QHBoxLayout(status_bar)
        status_layout.setContentsMargins(8, 0, 8, 0)
        self.status_label = QLabel("")
        self.status_label.setObjectName("statusLabel")
        status_layout.addWidget(self.status_label, stretch=1)
        layout.addWidget(status_bar)

    # ── Display ──

    def show_loading(self):
        """Called when the screen opens, before the first answer."""
        self._room = None
        if self.cards:
            self._apply_view()
        else:
            self._show_message("Chargement...")

    def set_state(self, status: str, radiators: list, detail: str = ""):
        """Apply the result of a HeatingWorker."""
        if status == ha.OK and radiators:
            self._show_radiators(radiators)
            self._set_status(f"Mis à jour à {datetime.now().strftime('%H:%M')}")
        elif status == ha.OK:
            self._show_message(
                "Aucun radiateur pour l'instant\n\n"
                "Ajoutez vos têtes thermostatiques dans Home Assistant,\n"
                "depuis un téléphone ou un ordinateur :\n"
                f"{ha.setup_url()}")
        elif status == ha.ONBOARDING:
            self._show_message(
                "Home Assistant est installé\n\n"
                "Créez votre compte depuis un téléphone\n"
                "ou un ordinateur connecté au même réseau :\n"
                f"{ha.setup_url()}")
        elif status == ha.AUTH:
            self._show_message(
                "Home Assistant refuse la connexion de l'écran\n\n"
                "Vérifiez dans son fichier configuration.yaml que les\n"
                "connexions locales (trusted_networks) sont autorisées.")
        elif self.cards:
            # A passing hiccup: keep the radiators on screen, flag it.
            self._set_status("Home Assistant ne répond pas", error=True)
        elif status == ha.UNREACHABLE:
            self._show_message(
                "Home Assistant ne répond pas encore\n\n"
                "Il lui faut quelques minutes après un redémarrage,\n"
                "et davantage juste après son installation.")
        else:
            self._show_message(f"Erreur Home Assistant\n\n{detail}".strip())

    def on_command_result(self, entity_id: str, success: bool):
        if success:
            return
        card = self.cards.get(entity_id)
        if card:
            card.release_hold()
        self._set_status("Commande non transmise au radiateur", error=True)

    def _show_message(self, text: str):
        self._clear_cards()
        self._clear_rooms()
        self._room = None
        self.title_label.setText("Chauffage")
        self.message_label.setText(text)
        self.scroll.hide()
        self.rooms_scroll.hide()
        self.message_label.show()
        self._set_status("")

    def _show_radiators(self, radiators: list):
        ids = [r.entity_id for r in radiators]
        if ids == list(self.cards):
            # Same radiators: update in place, so a finger on a button
            # (and a change not sent yet) survives the refresh.
            for radiator in radiators:
                self.cards[radiator.entity_id].update_from(radiator)
        else:
            self._clear_cards()
            for radiator in radiators:
                card = RadiatorCard(radiator)
                card.temperature_requested.connect(self.temperature_requested)
                card.mode_requested.connect(self.mode_requested)
                self.cards[radiator.entity_id] = card
                self.scroll_layout.insertWidget(self.scroll_layout.count() - 1, card)

        groups = group_by_room(radiators)
        names = [room for room, _ in groups]
        if names != list(self.room_cards):
            self._clear_rooms()
            for room in names:
                card = RoomCard(room)
                card.open_btn.clicked.connect(
                    lambda _=False, r=room: self._open_room(r))
                self.room_cards[room] = card
                self.rooms_layout.insertWidget(self.rooms_layout.count() - 1, card)
        self._groups = groups
        for room, members in groups:
            self.room_cards[room].update_from(
                [self.cards[r.entity_id] for r in members])
        if self._room not in names:
            self._room = None
        self._apply_view()

    def _apply_view(self):
        """Show the list of rooms, or the cards of the current room."""
        self.message_label.hide()
        single = len(self._groups) == 1
        if self._room is None and not single:
            self.title_label.setText("Chauffage")
            # Radiators may have been changed one by one in the meantime.
            for card in self.room_cards.values():
                card.render()
            self.scroll.hide()
            self.rooms_scroll.show()
            return
        room = self._groups[0][0] if single else self._room
        self.title_label.setText("Chauffage" if single else room)
        for card in self.cards.values():
            card.setVisible(room_of(card.radiator) == room)
        self.rooms_scroll.hide()
        self.scroll.show()

    def _open_room(self, room: str):
        self._room = room
        self.scroll.verticalScrollBar().setValue(0)
        self._apply_view()

    def _on_back(self):
        if self._room is not None and len(self._groups) > 1:
            self._room = None
            self._apply_view()
        else:
            self.back_to_home.emit()

    def _clear_cards(self):
        for card in self.cards.values():
            self.scroll_layout.removeWidget(card)
            card.deleteLater()
        self.cards = {}

    def _clear_rooms(self):
        for card in self.room_cards.values():
            self.rooms_layout.removeWidget(card)
            card.deleteLater()
        self.room_cards = {}
        self._groups = []

    def _set_status(self, text: str, error: bool = False):
        self.status_label.setText(text)
        self.status_label.setStyleSheet(
            f"color: {THEME_COLORS[get_theme()]['countdown_imminent']};"
            if error else "")
