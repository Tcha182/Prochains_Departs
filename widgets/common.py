"""Helpers shared by every screen: touch handling, page building blocks."""

from PyQt5.QtCore import Qt, pyqtSignal, QTimer, QEvent
from PyQt5.QtWidgets import (
    QWidget, QFrame, QLabel, QPushButton, QHBoxLayout, QVBoxLayout, QScrollArea,
    QScroller, QScrollerProperties, QApplication,
)

from styles import Icons, icon_style, set_state


# ─── Page building blocks ────────────────────────────────────────────────────

def make_page():
    """Empty page. Returns (page, its layout)."""
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)
    return page, layout


def make_label(text: str, name: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    return label


def make_icon_label(icon: str, px: int, name: str = "") -> QLabel:
    label = make_label(icon, name)
    label.setStyleSheet(icon_style(px))
    return label


def make_icon_button(icon: str, name: str, px: int, on_click) -> QPushButton:
    btn = QPushButton(icon)
    btn.setObjectName(name)
    btn.setStyleSheet(icon_style(px))
    btn.clicked.connect(lambda: on_click())
    return btn


def make_header_bar(parent_layout) -> QHBoxLayout:
    """Empty header bar. Returns its layout."""
    header = QFrame()
    header.setObjectName("headerBar")
    layout = QHBoxLayout(header)
    layout.setContentsMargins(12, 4, 12, 4)
    parent_layout.addWidget(header)
    return layout


def make_header(title: str, on_back, parent_layout):
    """Header bar with a back button. Returns (its layout, title label)."""
    layout = make_header_bar(parent_layout)
    layout.addWidget(make_icon_button(Icons.BACK, "backBtn", 28, on_back))
    label = make_label(title, "headerTitle")
    layout.addWidget(label, stretch=1)
    return layout, label


def make_status_bar(parent_layout):
    """Thin bar at the bottom. Returns (its layout, main label)."""
    bar = QFrame()
    bar.setObjectName("statusBar")
    layout = QHBoxLayout(bar)
    layout.setContentsMargins(8, 0, 8, 0)
    label = make_label("", "statusLabel")
    layout.addWidget(label, stretch=1)
    parent_layout.addWidget(bar)
    return layout, label


def make_scroll_list(parent_layout, spacing: int = 2, margin: int = 0):
    """Touch-scrolling list filling the page. Returns (scroll area, layout)."""
    scroll = make_touch_scroll_area()
    content = QWidget()
    layout = QVBoxLayout(content)
    layout.setContentsMargins(0, margin, 0, margin)
    layout.setSpacing(spacing)
    layout.addStretch()
    scroll.setWidget(content)
    parent_layout.addWidget(scroll, stretch=1)
    return scroll, layout


def fill_list(layout, rows: list):
    """Replace the content of a make_scroll_list() layout."""
    while layout.count() > 0:
        widget = layout.takeAt(0).widget()
        if widget:
            widget.hide()  # gone now, not at the next event loop turn
            widget.deleteLater()
    for row in rows:
        layout.addWidget(row)
    layout.addStretch()


def make_placeholder(text: str) -> QLabel:
    """What an empty list shows instead of rows."""
    label = make_label(text, "noDepartureLabel")
    label.setAlignment(Qt.AlignCenter)
    return label


def format_temp(value: float) -> str:
    """21.5 -> "21,5" (French decimal comma)."""
    return f"{value:.1f}".replace(".", ",")


def set_status_text(label: QLabel, text: str, error: bool = False):
    """Errors must stand out from the dim routine status text."""
    label.setText(text)
    set_state(label, "error" if error else "")


def make_line_badge(text: str, bg: str, fg: str, width: int, font_px: int,
                    padding_px: int) -> QLabel:
    """Coloured line number. Colours are hex without '#', possibly empty."""
    badge = QLabel(text)
    badge.setAlignment(Qt.AlignCenter)
    badge.setFixedWidth(width)
    badge.setStyleSheet(
        f"background-color: #{bg or 'FFFFFF'}; color: #{fg or '000000'}; "
        f"border-radius: 6px; padding: {padding_px}px 8px; "
        f"font-size: {font_px}px; font-weight: bold;")
    return badge


# ─── Touch helpers ───────────────────────────────────────────────────────────

def make_touch_scroll_area() -> QScrollArea:
    """Vertical-only scroll area with kinetic touch scrolling enabled."""
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    viewport = scroll.viewport()
    QScroller.grabGesture(viewport, QScroller.LeftMouseButtonGesture)
    scroller = QScroller.scroller(viewport)
    props = scroller.scrollerProperties()
    # Overshoot animations can leave the view stuck offset on slow devices,
    # and horizontal wobble fights the vertical-only layout.
    props.setScrollMetric(QScrollerProperties.HorizontalOvershootPolicy,
                          QScrollerProperties.OvershootAlwaysOff)
    props.setScrollMetric(QScrollerProperties.VerticalOvershootPolicy,
                          QScrollerProperties.OvershootAlwaysOff)
    # By default QScroller replays a withheld press into the child widget
    # after 0.25s, so resting a finger briefly before swiping presses the
    # item under it. Items in these scroll areas all activate on release,
    # so withhold the press for the whole gesture: a tap is replayed as
    # press+release on release, and a drag only ever scrolls.
    props.setScrollMetric(QScrollerProperties.MousePressEventDelay, 3600.0)
    scroller.setScrollerProperties(props)
    return scroll


class TappableFrame(QFrame):
    """Clickable frame safe to use inside a QScroller scroll area.

    Emits `tapped` on release only if the press didn't turn into a scroll
    drag — activating on press would fire while the user is trying to scroll.
    """

    tapped = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self._press_pos = None

    def mousePressEvent(self, event):
        self._press_pos = event.pos()
        event.accept()

    def mouseMoveEvent(self, event):
        event.accept()

    def mouseReleaseEvent(self, event):
        press_pos, self._press_pos = self._press_pos, None
        if press_pos is not None:
            moved = (event.pos() - press_pos).manhattanLength()
            if moved <= QApplication.startDragDistance() and self.rect().contains(event.pos()):
                self._flash()
                self.tapped.emit()
        event.accept()

    def event(self, event):
        # QScroller cancels a stolen press by ungrabbing the mouse.
        if event.type() == QEvent.UngrabMouse:
            self._press_pos = None
        return super().event(event)

    def _flash(self):
        """Brief highlight so a tap visibly registered (presses are withheld
        by the scroller, so there is no :pressed state to rely on)."""
        self.setProperty("tapFlash", True)
        self.style().unpolish(self)
        self.style().polish(self)
        QTimer.singleShot(150, self._unflash)

    def _unflash(self):
        try:
            self.setProperty("tapFlash", False)
            self.style().unpolish(self)
            self.style().polish(self)
        except RuntimeError:
            pass  # widget was deleted (page rebuilt) before the timer fired
