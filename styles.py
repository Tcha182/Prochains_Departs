"""Theme QSS stylesheets for 800x480 touchscreen display."""

import os

from PyQt5.QtGui import QFontDatabase
from PyQt5.QtWidgets import QApplication

_icon_font_family = ""


# ─── Material Icons ──────────────────────────────────────────────────────────

class Icons:
    """Material Icons codepoints (filled style)."""
    BUS = "\ue530"          # directions_bus
    METRO = "\ue56f"        # subway
    TRAM = "\ue571"         # tram
    TRAIN = "\ue570"        # train
    SETTINGS = "\ue8b8"     # settings
    REFRESH = "\ue5d5"      # refresh
    EDIT = "\ue3c9"         # edit
    BACK = "\ue5c4"         # arrow_back
    CLOSE = "\ue5cd"        # close
    CHEVRON_RIGHT = "\ue5cc"  # chevron_right
    LOCK = "\ue897"         # lock
    CHECK = "\ue5ca"        # check
    MOON = "\ue3a8"         # brightness_3
    ARROW_UP = "\ue5d8"     # arrow_upward
    ARROW_DOWN = "\ue5db"   # arrow_downward
    THERMOSTAT = "\uf076"   # thermostat
    CHART = "\ue6e1"        # show_chart
    VISIBILITY = "\ue8f4"   # visibility
    ADD = "\ue145"          # add


def load_icon_font():
    """Load the Material Icons font from the app directory."""
    global _icon_font_family
    font_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "MaterialIcons-Regular.ttf")
    if os.path.exists(font_path):
        font_id = QFontDatabase.addApplicationFont(font_path)
        if font_id >= 0:
            families = QFontDatabase.applicationFontFamilies(font_id)
            if families:
                _icon_font_family = families[0]
    return _icon_font_family


def icon_style(px: int) -> str:
    """Style for a widget showing an icon. It has to be a stylesheet: the
    application-wide one sets a font on every widget, which wins over
    setFont() and left icons tiny, or drawn from some other font."""
    return f"font-family: '{_icon_font_family}'; font-size: {px}px; font-weight: normal;"


# ─── Stylesheet: one template, filled from the palette of each theme ─────────

# token: (dark, light)
_PALETTE = {
    "bg": ("#0d1117", "#ffffff"),
    "text": ("#e6edf3", "#1f2328"),
    "strong": ("#f0f6fc", "#1f2328"),
    "muted": ("#8b949e", "#656d76"),
    "dim": ("#7d8590", "#656d76"),
    "move_disabled": ("#484f58", "#8c959f"),
    "faint": ("#484f58", "#afb8c1"),
    "border": ("#30363d", "#d0d7de"),
    "separator": ("#21262d", "#d0d7de"),
    "button": ("#21262d", "#eaeef2"),
    "key": ("#21262d", "#ffffff"),
    "mode_pressed": ("#21262d", "#f6f8fa"),
    "panel": ("#161b22", "#f6f8fa"),
    "accent": ("#58a6ff", "#0969da"),
    "green": ("#238636", "#1a7f37"),
    "green_pressed": ("#2ea043", "#218739"),
    "red": ("#da3633", "#cf222e"),
    "red_pressed": ("#b62324", "#a40e26"),
    "amber": ("#d29922", "#9a6700"),
    "traffic_text": ("#f0b72f", "#7d4e00"),
    "traffic_bg": ("#2d2410", "#fff8c5"),
    "gone": ("#f85149", "#cf222e"),
    "heating": ("#f0883e", "#bc4c00"),
    # Charts: checked for contrast and colour-blindness on both backgrounds
    "chart_line": ("#4493f8", "#0969da"),
    "chart_heat": ("#db6d28", "#bc4c00"),
    "connected": ("#3fb950", "#1a7f37"),
}

_QSS = """
QWidget {
    background-color: %(bg)s;
    color: %(text)s;
    font-family: "Segoe UI", "Roboto", "Noto Sans", sans-serif;
    font-size: 14px;
}

/* ── Header bar ── */
#headerBar {
    background-color: transparent;
    border-bottom: 1px solid %(border)s;
    min-height: 52px;
    max-height: 52px;
}
#headerTitle {
    color: %(strong)s;
    font-size: 18px;
    font-weight: bold;
}
#headerBtn {
    background-color: transparent;
    border: 1px solid %(border)s;
    border-radius: 8px;
    color: %(muted)s;
    min-width: 44px;
    min-height: 44px;
    max-width: 44px;
    max-height: 44px;
    font-size: 20px;
    font-weight: bold;
}
#headerBtn[state="active"] {
    background-color: %(border)s;
    color: %(strong)s;
}
#headerBtn:pressed {
    background-color: %(border)s;
    color: %(strong)s;
}

/* ── Status bar ── */
#statusBar {
    background-color: %(bg)s;
    border-top: 1px solid %(separator)s;
    min-height: 24px;
    max-height: 24px;
    padding: 0 8px;
}
#statusLabel {
    color: %(muted)s;
    font-size: 13px;
}
#statusLabel[state="error"] {
    color: %(amber)s;
}

/* ── Undo bar ── */
#undoBar {
    background-color: %(panel)s;
    border-top: 1px solid %(border)s;
}
#undoLabel {
    background-color: transparent;
    font-size: 15px;
}
#undoBtn {
    background-color: %(button)s;
    border: 1px solid %(border)s;
    border-radius: 8px;
    color: %(accent)s;
    font-size: 16px;
    font-weight: bold;
    min-height: 44px;
    padding: 0 20px;
}

/* ── Scroll area ── */
QScrollArea {
    border: none;
    background-color: transparent;
}
QScrollArea > QWidget > QWidget {
    background-color: transparent;
}
QScrollBar:vertical {
    background: %(bg)s;
    width: 6px;
    margin: 0;
    border-radius: 3px;
}
QScrollBar::handle:vertical {
    background: %(border)s;
    min-height: 30px;
    border-radius: 3px;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: none;
}

/* ── Favourite group card ── */
#favouriteGroup {
    background-color: transparent;
    border: none;
    border-top: 1px solid %(separator)s;
    border-radius: 0;
    margin: 0 4px;
}
#staleLabel {
    color: %(amber)s;
    font-size: 14px;
}
#trafficLabel {
    color: %(traffic_text)s;
    background-color: %(traffic_bg)s;
    border-radius: 6px;
    font-size: 14px;
    padding: 4px 6px;
}
#moveBtn {
    background-color: %(border)s;
    border: none;
    border-radius: 8px;
    color: %(text)s;
}
#moveBtn:disabled {
    color: %(move_disabled)s;
}
#headerClock {
    color: %(strong)s;
    font-size: 26px;
    font-weight: bold;
}
#headerDate {
    color: %(muted)s;
    font-size: 14px;
}
#groupHeader {
    color: %(strong)s;
    font-size: 17px;
    font-weight: bold;
}
#deleteBtn {
    background-color: %(red)s;
    border: none;
    border-radius: 8px;
    color: white;
}
#deleteBtn:pressed {
    background-color: %(red_pressed)s;
}

/* ── Departure card ── */
#destinationLabel {
    color: %(text)s;
    font-size: 16px;
}
#departureStatus {
    color: %(muted)s;
    font-size: 15px;
}
#countdownLabel {
    color: %(text)s;
    font-size: 26px;
    font-weight: bold;
}
#countdownLabel[state="imminent"] {
    color: %(amber)s;
}
#countdownLabel[state="gone"] {
    color: %(gone)s;
}
#clockLabel {
    color: %(muted)s;
    font-size: 18px;
}

/* ── Empty state ── */
#emptyLabel {
    color: %(dim)s;
    font-size: 16px;
    qproperty-alignment: AlignCenter;
}

/* ── No departure label ── */
#noDepartureLabel {
    color: %(muted)s;
    font-size: 15px;
    font-style: italic;
    padding: 4px 0;
}

/* ── Search screen ── */
#searchInput {
    background-color: %(bg)s;
    border: 1px solid %(border)s;
    border-radius: 8px;
    color: %(text)s;
    font-size: 16px;
    padding: 10px 14px;
    min-height: 40px;
}
#searchInput:focus {
    border-color: %(accent)s;
}
#searchField {
    background-color: %(bg)s;
    border: 1px solid %(border)s;
    border-radius: 8px;
    min-height: 48px;
}
#searchFieldText {
    color: %(muted)s;
    font-size: 16px;
}
#resultItem {
    background-color: transparent;
    border: 1px solid %(border)s;
    border-radius: 10px;
    padding: 10px 14px;
    margin: 3px 8px;
    min-height: 44px;
}
#resultTitle {
    color: %(text)s;
    font-size: 16px;
    font-weight: bold;
}
#resultSubtitle {
    color: %(muted)s;
    font-size: 13px;
}

/* ── Mode selection buttons ── */
#modeBtn {
    background-color: transparent;
    border: 1px solid %(border)s;
    border-radius: 12px;
    color: %(text)s;
    font-size: 16px;
    font-weight: bold;
    padding: 12px;
}
#modeBtn:pressed {
    background-color: %(mode_pressed)s;
}

/* ── Back / action buttons ── */
#backBtn {
    background-color: transparent;
    border: 1px solid %(border)s;
    border-radius: 8px;
    color: %(muted)s;
    min-width: 44px;
    min-height: 44px;
    max-width: 44px;
    max-height: 44px;
    font-size: 22px;
    font-weight: bold;
}
#backBtn:pressed {
    background-color: %(border)s;
    color: %(strong)s;
}
#addFavBtn {
    background-color: %(green)s;
    border: none;
    border-radius: 8px;
    color: #ffffff;
    font-size: 16px;
    font-weight: bold;
    min-height: 48px;
    margin: 8px;
    padding: 0 20px;
}
#addFavBtn:pressed {
    background-color: %(green_pressed)s;
}

#retryBtn {
    background-color: %(button)s;
    border: 1px solid %(border)s;
    border-radius: 8px;
    font-size: 16px;
    font-weight: bold;
    min-height: 48px;
    padding: 0 28px;
}

/* ── Direction choice buttons ── */
#directionBtn {
    background-color: transparent;
    border: 1px solid %(border)s;
    border-radius: 10px;
    color: %(text)s;
    font-size: 16px;
    font-weight: bold;
    min-height: 56px;
    margin: 4px 8px;
    padding: 12px 18px;
    text-align: left;
}
#directionBtn:pressed {
    background-color: %(panel)s;
    border-color: %(accent)s;
}

/* ── Loading spinner label ── */
#loadingLabel {
    color: %(muted)s;
    font-size: 14px;
    qproperty-alignment: AlignCenter;
}

/* ── Step title ── */
#stepTitle {
    color: %(muted)s;
    font-size: 14px;
    font-weight: bold;
    padding: 4px 12px;
}

/* ── Tap feedback flash ── */
#resultItem[tapFlash="true"], #wifiItem[tapFlash="true"],
#settingsRow[tapFlash="true"], #modeBtn[tapFlash="true"] {
    background-color: %(button)s;
}

/* ── Settings screen ── */
#settingsRow {
    background-color: transparent;
    border: 1px solid %(border)s;
    border-radius: 10px;
    padding: 8px 14px;
    margin: 2px 8px;
    min-height: 36px;
}
#settingsLabel {
    color: %(text)s;
    font-size: 15px;
    font-weight: bold;
}
#settingsValue {
    color: %(muted)s;
    font-size: 14px;
}
#settingsInput {
    background-color: %(bg)s;
    border: 1px solid %(border)s;
    border-radius: 8px;
    color: %(text)s;
    font-size: 15px;
    padding: 8px 12px;
    min-height: 36px;
}
#settingsInput:focus {
    border-color: %(accent)s;
}
#wifiItem {
    background-color: transparent;
    border: 1px solid %(border)s;
    border-radius: 10px;
    padding: 8px 14px;
    margin: 2px 8px;
    min-height: 40px;
}
#settingsValue[state="ok"], #wifiSignal[state="ok"] {
    color: %(connected)s;
}
#settingsValue[state="error"] {
    color: %(amber)s;
}
#wifiSignal {
    color: %(muted)s;
    font-size: 12px;
}
#saveBtn {
    background-color: %(green)s;
    border: none;
    border-radius: 8px;
    color: #ffffff;
    font-size: 15px;
    font-weight: bold;
    min-height: 44px;
    margin: 8px;
    padding: 0 20px;
}
#saveBtn:pressed {
    background-color: %(green_pressed)s;
}
/* ── Virtual keyboard ── */
#virtualKeyboard {
    background-color: %(panel)s;
    border-top: 1px solid %(border)s;
}
#kbKey {
    background-color: %(key)s;
    border: 1px solid %(border)s;
    border-radius: 6px;
    color: %(text)s;
    font-size: 16px;
    font-weight: bold;
    min-width: 36px;
    min-height: 38px;
}
#kbKey:pressed {
    background-color: %(border)s;
}
#kbKeyOk {
    background-color: %(green)s;
    border: none;
    border-radius: 6px;
    color: #ffffff;
    font-size: 14px;
    font-weight: bold;
    min-width: 72px;
    min-height: 38px;
}
#kbKeyOk:pressed {
    background-color: %(green_pressed)s;
}

/* ── Heating screen ── */
#radiatorCard {
    background-color: transparent;
    border: 1px solid %(border)s;
    border-radius: 10px;
    margin: 0 8px;
}
#radiatorName {
    color: %(text)s;
    font-size: 19px;
    font-weight: bold;
}
#radiatorInfo {
    color: %(muted)s;
    font-size: 14px;
}
#radiatorInfo[state="heating"] {
    color: %(heating)s;
}
#radiatorTarget {
    color: %(text)s;
    font-size: 32px;
    font-weight: bold;
}
#radiatorTarget[state="range"] {
    font-size: 21px;
}
#radiatorTarget:disabled {
    color: %(faint)s;
}
#tempBtn {
    background-color: %(button)s;
    border: none;
    border-radius: 10px;
    color: %(text)s;
    font-size: 30px;
    font-weight: bold;
    min-width: 64px;
    max-width: 64px;
    min-height: 64px;
    max-height: 64px;
}
#tempBtn:pressed {
    background-color: %(border)s;
}
#tempBtn:disabled {
    color: %(faint)s;
}
#radiatorModeBtn {
    background-color: transparent;
    border: 1px solid %(border)s;
    border-radius: 10px;
    color: %(muted)s;
    font-size: 15px;
    font-weight: bold;
    min-width: 112px;
    max-width: 112px;
    min-height: 64px;
    max-height: 64px;
}
#radiatorModeBtn:pressed {
    background-color: %(border)s;
}
#radiatorModeBtn:disabled {
    color: %(faint)s;
}
#roomBtn {
    background-color: transparent;
    border: none;
    border-radius: 8px;
    min-height: 72px;
}
#roomBtn:pressed {
    background-color: %(border)s;
}
#roomChevron {
    color: %(muted)s;
    font-size: 30px;
}
#temperatureChart {
    qproperty-lineColor: %(chart_line)s;
    qproperty-heatColor: %(chart_heat)s;
    qproperty-inkColor: %(muted)s;
    qproperty-gridColor: %(separator)s;
}
#periodBtn {
    background-color: transparent;
    border: 1px solid %(border)s;
    border-radius: 8px;
    color: %(muted)s;
    font-size: 15px;
    font-weight: bold;
    min-width: 84px;
    min-height: 42px;
}
#periodBtn[state="active"] {
    background-color: %(border)s;
    color: %(strong)s;
}
#legendSwatch {
    min-width: 18px;
    max-width: 18px;
    min-height: 2px;
    max-height: 2px;
    background-color: %(chart_line)s;
}
#legendSwatch[state="target"] {
    background-color: transparent;
    border-top: 2px dashed %(muted)s;
    max-height: 0px;
    min-height: 0px;
}
#legendSwatch[state="heat"] {
    background-color: %(chart_heat)s;
    min-height: 10px;
    max-height: 10px;
}
#heatingMessage {
    color: %(muted)s;
    font-size: 17px;
    padding: 0 24px;
}
"""


def build_qss(theme: str) -> str:
    """The full stylesheet for "dark" or "light"."""
    column = 0 if theme == "dark" else 1
    return _QSS % {token: colors[column] for token, colors in _PALETTE.items()}


def set_theme(name: str) -> None:
    """Apply a theme to the whole application."""
    app = QApplication.instance()
    if app:
        app.setStyleSheet(build_qss(name))


def set_state(widget, state: str) -> None:
    """Switch the variant of a widget's style ([state="..."] in the
    stylesheet, "" for the normal one). Only touches it on a change:
    restyling forces a relayout, which stutters scrolling on the Pi."""
    if (widget.property("state") or "") != state:
        widget.setProperty("state", state)
        widget.style().unpolish(widget)
        widget.style().polish(widget)
