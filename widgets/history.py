"""Heating history: one temperature chart per room, or per radiator."""

import math
import time
from datetime import datetime, timedelta

from PyQt5.QtCore import QPointF, QRectF, Qt, pyqtProperty, pyqtSignal
from PyQt5.QtGui import QColor, QFontMetrics, QPainter, QPen, QPixmap, QPolygonF
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from ha import heating_seconds
from styles import set_state
from widgets.common import (
    fill_list, format_temp, make_label, make_placeholder, make_scroll_list,
)

PERIODS = [(24, "24 h"), (7 * 24, "7 jours")]
DAYS = ["lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim."]
MIN_RANGE = 2.0  # °C: a steady room must not look like a roller coaster


def format_duration(seconds: float) -> str:
    minutes = round(seconds / 60)
    return f"{minutes // 60} h {minutes % 60:02d}" if minutes >= 60 else f"{minutes} min"


def _color_property(name):
    """A colour the stylesheet sets, so that charts follow the theme."""
    def getter(self):
        return self._colors.get(name, QColor("gray"))

    def setter(self, color):
        self._colors[name] = QColor(color)
        self._plot = None
        self.update()

    return pyqtProperty(QColor, getter, setter)


class TemperatureChart(QWidget):
    """Measured temperature, target (dashed) and heating periods (shaded).
    Tapping it picks a moment, for the card to spell out."""

    picked = pyqtSignal(object)  # HeatingPoint in force then, or None

    lineColor = _color_property("line")
    heatColor = _color_property("heat")
    inkColor = _color_property("ink")
    gridColor = _color_property("grid")

    LEFT, RIGHT, TOP, BOTTOM = 40, 12, 8, 22

    def __init__(self, points: list, start: float, end: float, height: int, parent=None):
        super().__init__(parent)
        self.setObjectName("temperatureChart")
        self.setFixedHeight(height)
        self._colors = {}
        self._points = points
        self._start, self._end = start, end
        self._cursor = None  # epoch seconds
        # Drawn once, then reused: a week is thousands of points, too many to
        # redraw on every frame of a scroll on the Pi.
        self._plot = None

        values = [v for p in points for v in (p.temperature, p.target) if v is not None]
        low, high = min(values, default=18.0), max(values, default=20.0)
        spare = max(0.0, MIN_RANGE - (high - low)) / 2
        self._low, self._high = low - spare - 0.2, high + spare + 0.2

    # ── Geometry ──

    def _area(self) -> QRectF:
        return QRectF(self.LEFT, self.TOP, self.width() - self.LEFT - self.RIGHT,
                      self.height() - self.TOP - self.BOTTOM)

    def _x(self, when: float) -> float:
        area = self._area()
        return area.left() + area.width() * (when - self._start) / (self._end - self._start)

    def _y(self, value: float) -> float:
        area = self._area()
        return area.bottom() - area.height() * (value - self._low) / (self._high - self._low)

    def degree_ticks(self) -> list:
        """Whole degrees, as many as fit without crowding."""
        room = max(2, int(self._area().height() // 28))
        step = next(s for s in (1, 2, 5, 10, 20, 50)
                    if (self._high - self._low) / s <= room)
        first = math.ceil(self._low / step) * step
        return list(range(first, math.floor(self._high) + 1, step))

    def time_ticks(self) -> list:
        """[(epoch, label)]: every 6 hours, or every midnight over days."""
        daily = self._end - self._start > 2 * 86400
        tick = datetime.fromtimestamp(self._start).replace(
            hour=0, minute=0, second=0, microsecond=0)
        ticks = []
        while tick.timestamp() <= self._end:
            if tick.timestamp() >= self._start:
                label = f"{DAYS[tick.weekday()]} {tick.day}" if daily else f"{tick.hour} h"
                ticks.append((tick.timestamp(), label))
            tick += timedelta(hours=24 if daily else 6)
        return ticks

    # ── Drawing ──

    def _spans(self, value_of) -> list:
        """[(value, from, to)] of the periods where `value_of` a point holds
        one same value, other than None or False."""
        spans = []
        ends = [p.time for p in self._points[1:]] + [self._end]
        for point, end in zip(self._points, ends):
            value = value_of(point)
            if value is None or value is False:
                continue
            if spans and spans[-1][0] == value and spans[-1][2] == point.time:
                spans[-1] = (value, spans[-1][1], end)
            else:
                spans.append((value, point.time, end))
        return spans

    def _draw(self, painter: QPainter):
        area = self._area()
        painter.setRenderHint(QPainter.Antialiasing)
        font = painter.font()
        font.setPixelSize(13)
        painter.setFont(font)
        metrics = QFontMetrics(font)

        # Heating: a light wash, with a solid strip at the foot
        wash = QColor(self.heatColor)
        wash.setAlphaF(0.12)
        for _on, begin, end in self._spans(lambda p: p.heating):
            left, right = self._x(begin), self._x(end)
            width = max(1.0, right - left)
            painter.fillRect(QRectF(left, area.top(), width, area.height()), wash)
            painter.fillRect(QRectF(left, area.bottom() - 4, width, 4), self.heatColor)

        for degrees in self.degree_ticks():
            y = round(self._y(degrees)) + 0.5
            painter.setPen(QPen(self.gridColor, 1))
            painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            painter.setPen(self.inkColor)
            painter.drawText(QRectF(0, y - 10, self.LEFT - 8, 20),
                             Qt.AlignRight | Qt.AlignVCenter, f"{degrees}°")
        painter.setPen(self.inkColor)
        for when, label in self.time_ticks():
            half = metrics.horizontalAdvance(label) / 2
            x = min(max(self._x(when), area.left() + half), self.width() - half - 2)
            painter.drawText(QPointF(x - half, self.height() - 5), label)

        pen = QPen(self.inkColor, 1.5)
        pen.setDashPattern([4, 3])
        painter.setPen(pen)
        for target, begin, end in self._spans(lambda p: p.target):
            painter.drawLine(QPointF(self._x(begin), self._y(target)),
                             QPointF(self._x(end), self._y(target)))

        painter.setPen(QPen(self.lineColor, 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        for line in self.lines():
            painter.drawPolyline(QPolygonF(
                [QPointF(self._x(t), self._y(v)) for t, v in line]))

    def lines(self) -> list:
        """[[(time, temperature)]]: unbroken stretches of measurements."""
        lines, line = [], []
        for point in self._points:
            if point.temperature is None:
                if line:
                    line.append((point.time, line[-1][1]))
                    lines.append(line)
                line = []
            else:
                line.append((point.time, point.temperature))
        if line:  # the last reading still holds
            lines.append(line + [(self._end, line[-1][1])])
        return lines

    def paintEvent(self, _event):
        ratio = self.devicePixelRatioF()
        if self._plot is None or self._plot.size() != self.size() * ratio:
            self._plot = QPixmap(self.size() * ratio)
            self._plot.setDevicePixelRatio(ratio)
            self._plot.fill(Qt.transparent)
            plot = QPainter(self._plot)
            plot.setFont(self.font())
            self._draw(plot)
            plot.end()
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._plot)
        point = self.point_at(self._cursor)
        if point:
            area, x = self._area(), self._x(self._cursor)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(QPen(self.inkColor, 1))
            painter.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
            if point.temperature is not None:
                painter.setPen(QPen(self.palette().window().color(), 2))
                painter.setBrush(self.lineColor)
                painter.drawEllipse(QPointF(x, self._y(point.temperature)), 5, 5)

    # ── Touch ──

    def point_at(self, when):
        """The point in force at a time, None if there is none."""
        if when is None:
            return None
        return next((p for p in reversed(self._points) if p.time <= when), None)

    def pick(self, x: float):
        area = self._area()
        share = min(max((x - area.left()) / area.width(), 0.0), 1.0)
        when = self._start + share * (self._end - self._start)
        point = self.point_at(when)
        self._cursor = when if point else None
        self.picked.emit((when, point) if point else None)
        self.update()

    def mousePressEvent(self, event):
        event.accept()  # to get the release

    def mouseReleaseEvent(self, event):
        # After a drag, the scroll area sends a release far away instead
        if self.rect().contains(event.pos()):
            self.pick(event.x())


class ChartCard(QFrame):
    """A name, what the chart says in words, and the chart."""

    def __init__(self, name: str, points: list, start: float, end: float,
                 height: int, parent=None):
        super().__init__(parent)
        self.setObjectName("radiatorCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 4, 4)
        layout.setSpacing(4)
        header = QHBoxLayout()
        header.setContentsMargins(6, 0, 10, 0)
        header.addWidget(make_label(name, "radiatorName"), stretch=1)
        self.readout = make_label(
            f"Chauffe : {format_duration(heating_seconds(points, end))}", "radiatorInfo")
        header.addWidget(self.readout)
        layout.addLayout(header)
        self.chart = TemperatureChart(points, start, end, height)
        self.chart.picked.connect(self._on_picked)
        layout.addWidget(self.chart)

    def _on_picked(self, picked):
        if picked is None:
            return
        when, point = picked
        moment = datetime.fromtimestamp(when)
        parts = [f"{DAYS[moment.weekday()]} {moment:%H:%M}"]
        if point.temperature is not None:
            parts.append(f"{format_temp(point.temperature)} °C")
        if point.target is not None:
            parts.append(f"consigne {format_temp(point.target)} °C")
        if point.heating:
            parts.append("chauffe")
        self.readout.setText("  ·  ".join(parts))


class HistoryView(QWidget):
    """The charts, below a choice of period and the legend."""

    # {name: [entity_id]}, hours
    requested = pyqtSignal(object, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hours = PERIODS[0][0]
        self._subjects = {}  # {name: [entity_id]}, one chart each

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        bar = QHBoxLayout()
        bar.setContentsMargins(12, 6, 16, 2)
        bar.setSpacing(8)
        self.period_btns = {}
        for hours, label in PERIODS:
            btn = QPushButton(label)
            btn.setObjectName("periodBtn")
            btn.clicked.connect(lambda _=False, h=hours: self.set_period(h))
            self.period_btns[hours] = btn
            bar.addWidget(btn)
        bar.addStretch()
        for key, text in (("line", "Température"), ("target", "Consigne"),
                          ("heat", "Chauffe")):
            swatch = QFrame()
            swatch.setObjectName("legendSwatch")
            set_state(swatch, key)
            bar.addWidget(swatch, alignment=Qt.AlignVCenter)
            bar.addWidget(make_label(text, "radiatorInfo"))
            bar.addSpacing(6)
        layout.addLayout(bar)
        self.scroll, self.results = make_scroll_list(layout, 6, 6)
        self._mark_period()

    def _mark_period(self):
        for hours, btn in self.period_btns.items():
            set_state(btn, "active" if hours == self._hours else "")

    def open(self, subjects: dict):
        self._subjects = subjects
        self._load()

    def set_period(self, hours: int):
        self._hours = hours
        self._mark_period()
        self._load()

    def reload(self):
        self.requested.emit(self._subjects, self._hours)

    def _load(self):
        fill_list(self.results, [make_placeholder("Chargement...")])
        self.scroll.verticalScrollBar().setValue(0)
        self.reload()

    def _is_current(self, subjects: dict, hours: int) -> bool:
        return subjects == self._subjects and hours == self._hours

    def show_history(self, subjects: dict, hours: int, history: dict):
        """`history` is {name: [HeatingPoint]}, the answer to a request."""
        if not self._is_current(subjects, hours):
            return  # another period or room was chosen meanwhile
        end = time.time()
        start = end - hours * 3600
        height = 262 if len(subjects) == 1 else 120
        cards = [ChartCard(name, history[name], start, end, height)
                 for name in subjects if history.get(name)]
        fill_list(self.results, cards or [make_placeholder("Pas encore d'historique")])

    def show_error(self, subjects: dict, hours: int, message: str):
        if self._is_current(subjects, hours):
            fill_list(self.results, [make_placeholder(message)])
