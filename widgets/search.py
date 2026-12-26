"""Search screen: by stop name, or by mode then line, then direction."""

from functools import partial

from PyQt5.QtCore import Qt, pyqtSignal, QTimer
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLineEdit,
    QStackedWidget, QGridLayout,
)

import idfm
from models import Favourite, LineAtStop, StopAreaMatch, StopOnLine, is_same_place, normalize
from styles import Icons
from widgets.common import (
    TappableFrame, fill_list, make_header, make_icon_label, make_label,
    make_line_badge, make_page, make_placeholder, make_scroll_list,
)


TRANSPORT_MODES = [  # (label, API value, icon)
    ("Bus", "bus", Icons.BUS),
    ("Métro", "metro", Icons.METRO),
    ("Tramway", "tram", Icons.TRAM),
    ("Train / RER", "rail", Icons.TRAIN),
]
TRANSPORT_MODE_LABELS = {mode: label for label, mode, _icon in TRANSPORT_MODES}

MIN_STOP_QUERY = 2  # letters before searching stops by name


class ListPage(QWidget):
    """A step of the search: title, optional text field, then a list of
    results, or what is going on instead (loading, error with a retry)."""

    text_changed = pyqtSignal(str)

    def __init__(self, title: str, on_back, placeholder: str = ""):
        super().__init__()
        self._retry = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        make_header(title, on_back, layout)

        self.subtitle = make_label("", "stepTitle")
        self.subtitle.hide()
        layout.addWidget(self.subtitle)

        self.input = None
        if placeholder:
            box = QHBoxLayout()
            box.setContentsMargins(8, 4, 8, 4)
            self.input = QLineEdit()
            self.input.setObjectName("searchInput")
            self.input.setPlaceholderText(placeholder)
            self.input.textChanged.connect(self.text_changed)
            box.addWidget(self.input)
            layout.addLayout(box)

        self.message = make_label("", "loadingLabel")
        self.message.setWordWrap(True)
        self.message.hide()
        layout.addWidget(self.message)
        self.retry_btn = QPushButton("Réessayer")
        self.retry_btn.setObjectName("retryBtn")
        self.retry_btn.clicked.connect(lambda: self._retry())
        self.retry_btn.hide()
        layout.addSpacing(6)
        layout.addWidget(self.retry_btn, alignment=Qt.AlignHCenter)

        self.scroll, self.results = make_scroll_list(layout)

    def set_subtitle(self, text: str):
        self.subtitle.setText(text)
        self.subtitle.setVisible(bool(text))

    def _show(self, message: str, rows: list, retry=None):
        self.message.setText(message)
        self.message.setVisible(bool(message))
        self._retry = retry
        self.retry_btn.setVisible(retry is not None)
        fill_list(self.results, rows)
        self.scroll.verticalScrollBar().setValue(0)

    def clear(self):
        self._show("", [])

    def show_loading(self, message: str):
        self._show(message, [])

    def show_error(self, message: str, retry):
        self._show(message, [], retry)

    def show_rows(self, rows: list, if_empty: str, notice: str = ""):
        self._show(notice, rows or [make_placeholder(if_empty)])


class SearchScreen(QWidget):
    """Two flows to add a favourite:

    line-first:  transport type -> line -> stop -> direction
    stop-first:  stop name -> line at that stop -> direction
    """

    favourite_added = pyqtSignal(object)  # emits Favourite
    back_to_home = pyqtSignal()

    TYPING_PAUSE_MS = 600

    def __init__(self, run_task, parent=None):
        """`run_task(work, on_done)`: see tasks.TaskRunner.run."""
        super().__init__(parent)
        self._run_task = run_task
        # Identifies the latest request: the answer to an earlier one must
        # not land on the current step (stops of line A under line B).
        self._request_id = 0
        self._history = []  # pages for the back button
        self._mode = ""     # transportmode API value
        self._line = None   # LineAtStop
        self._stop = None   # StopOnLine
        self._all_stops = []  # of the line, before filtering

        self._typing_timer = QTimer(self)
        self._typing_timer.setSingleShot(True)
        self._typing_timer.setInterval(self.TYPING_PAUSE_MS)
        self._typing_timer.timeout.connect(self._search_typed_text)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack)

        self.start_page = self._build_start_page()
        self.line_page = ListPage("Chercher une ligne", self._go_back, "Numéro de ligne...")
        self.stop_page = ListPage("Choisir un arrêt", self._go_back, "Filtrer les arrêts...")
        self.stop_search_page = ListPage("Chercher un arrêt", self._go_back, "Nom de l'arrêt...")
        self.stop_lines_page = ListPage("Choisir une ligne", self._go_back)
        self.direction_page = ListPage("Choisir une direction", self._go_back)
        for page in (self.start_page, self.line_page, self.stop_page,
                     self.stop_search_page, self.stop_lines_page, self.direction_page):
            self.stack.addWidget(page)
        self.line_page.text_changed.connect(self._on_typing)
        self.stop_search_page.text_changed.connect(self._on_typing)
        self.stop_page.text_changed.connect(self._on_stop_filter_changed)

    # ── Navigation and requests ──

    def reset(self):
        """Back to the first step, with nothing typed or selected."""
        self._cancel_request()
        self._history.clear()
        for page in (self.line_page, self.stop_page, self.stop_search_page):
            page.input.clear()
        self._typing_timer.stop()  # clearing counts as typing
        self.stack.setCurrentWidget(self.start_page)

    def set_bottom_inset(self, px: int):
        """Keep the lists clear of the on-screen keyboard."""
        self.layout().setContentsMargins(0, 0, 0, px)

    def _open(self, page):
        self._cancel_request()
        self._history.append(self.stack.currentWidget())
        self.stack.setCurrentWidget(page)

    def _go_back(self):
        self._cancel_request()
        if self._history:
            self.stack.setCurrentWidget(self._history.pop())
        else:
            self.back_to_home.emit()

    def _cancel_request(self):
        """Whatever was being typed or waited for is no longer wanted."""
        self._typing_timer.stop()
        self._request_id += 1

    def _request(self, page: ListPage, loading: str, work, on_result):
        """Run `work` and hand its result to `on_result`, showing on `page`
        that it is loading, or that it failed."""
        self._request_id += 1
        request_id = self._request_id
        page.show_loading(loading)

        def done(result, error):
            if request_id != self._request_id:
                return
            if error:
                page.show_error(str(error),
                                retry=lambda: self._request(page, loading, work, on_result))
            else:
                on_result(result)

        self._run_task(work, done)

    # ── Start page: which flow ──

    def _build_start_page(self):
        page, layout = make_page()
        make_header("Ajouter un arrêt", self._go_back, layout)

        # Looks like a text field, but the typing happens on the next page,
        # right above its results.
        box = QHBoxLayout()
        box.setContentsMargins(8, 8, 8, 4)
        field = TappableFrame()
        field.setObjectName("searchField")
        field_layout = QHBoxLayout(field)
        field_layout.setContentsMargins(14, 4, 14, 4)
        field_layout.addWidget(make_label("Chercher un arrêt par nom...", "searchFieldText"))
        field.tapped.connect(self._open_stop_search)
        box.addWidget(field)
        layout.addLayout(box)

        layout.addWidget(make_label("ou choisir une ligne", "stepTitle"))
        grid = QGridLayout()
        grid.setContentsMargins(16, 4, 16, 16)
        grid.setSpacing(12)
        for i, (label, mode, icon) in enumerate(TRANSPORT_MODES):
            card = TappableFrame()
            card.setObjectName("modeBtn")
            card_layout = QVBoxLayout(card)
            card_layout.setAlignment(Qt.AlignCenter)
            card_layout.setSpacing(4)
            for widget in (make_icon_label(icon, 48), make_label(label, "resultTitle")):
                widget.setAlignment(Qt.AlignCenter)
                card_layout.addWidget(widget)
            card.tapped.connect(partial(self._on_mode_selected, mode))
            grid.addWidget(card, i // 2, i % 2)
        layout.addLayout(grid, stretch=1)
        return page

    # ── Typing (lines by number, stops by name) ──

    def _on_typing(self, _text=""):
        self._request_id += 1  # an answer on its way is already outdated
        self._typing_timer.start()

    def _search_typed_text(self):
        if self.stack.currentWidget() is self.line_page:
            self._search_lines()
        elif self.stack.currentWidget() is self.stop_search_page:
            self._search_stops()

    # ── Line-first flow ──

    def _on_mode_selected(self, mode: str):
        self._mode = mode
        self.line_page.input.clear()
        self.line_page.set_subtitle(TRANSPORT_MODE_LABELS.get(mode, mode))
        self._open(self.line_page)
        self._search_lines()  # all the lines of this mode, to begin with

    def _search_lines(self):
        query = self.line_page.input.text().strip()
        self._request(self.line_page, "Recherche...",
                      partial(idfm.search_lines, query, self._mode), self._show_lines)

    def _show_lines(self, results):
        self.line_page.show_rows(
            [self._line_row(line, self._on_line_selected) for line in results.items],
            if_empty="Aucun résultat",
            notice="Liste incomplète : précisez le numéro" if results.truncated else "")

    def _on_line_selected(self, line: LineAtStop):
        self._line = line
        self._all_stops = []
        self.stop_page.input.clear()
        self.stop_page.set_subtitle(line.line_name)
        self._open(self.stop_page)
        self._request(self.stop_page, "Chargement des arrêts...",
                      partial(idfm.stops_on_line, line.line_id), self._on_line_stops)

    def _on_line_stops(self, stops: list):
        self._all_stops = stops
        self._show_line_stops()

    def _on_stop_filter_changed(self, _text):
        if self._all_stops:  # else still loading: filtered on arrival
            self._show_line_stops()

    def _show_line_stops(self):
        query = normalize(self.stop_page.input.text())
        self.stop_page.show_rows(
            [self._result_row(stop.stop_name, "", partial(self._on_stop_selected, stop))
             for stop in self._all_stops if query in normalize(stop.stop_name)],
            if_empty="Aucun arrêt trouvé")

    # ── Stop-first flow ──

    def _open_stop_search(self):
        self._open(self.stop_search_page)
        self._search_stops()  # for a name typed earlier, if any
        self.stop_search_page.input.setFocus()  # brings the keyboard up

    def _search_stops(self):
        query = self.stop_search_page.input.text().strip()
        if len(query) < MIN_STOP_QUERY:
            self.stop_search_page.clear()
            return
        self._request(self.stop_search_page, "Recherche...",
                      partial(idfm.search_stops, query), self._show_stops)

    def _show_stops(self, results):
        self.stop_search_page.show_rows(
            [self._result_row(match.stop_name, match.town,
                              partial(self._on_stop_area_selected, match))
             for match in results.items],
            if_empty="Aucun arrêt trouvé",
            notice="Liste incomplète : précisez le nom" if results.truncated else "")

    def _on_stop_area_selected(self, match: StopAreaMatch):
        self.stop_lines_page.set_subtitle(
            f"{match.stop_name} ({match.town})" if match.town else match.stop_name)
        self._open(self.stop_lines_page)

        def show_lines(lines):
            self.stop_lines_page.show_rows(
                [self._line_row(line, partial(self._on_line_at_stop_selected, match))
                 for line in lines],
                if_empty="Aucune ligne trouvée")

        self._request(self.stop_lines_page, "Chargement des lignes...",
                      partial(idfm.lines_by_id, list(match.routes)), show_lines)

    def _on_line_at_stop_selected(self, match: StopAreaMatch, line: LineAtStop):
        self._line = line
        self._on_stop_selected(StopOnLine(match.stop_name, match.routes.get(line.line_id, "")))

    # ── Last step of both flows: direction ──

    def _on_stop_selected(self, stop: StopOnLine):
        self._stop = stop
        self.direction_page.set_subtitle(f"{stop.stop_name} - {self._line.line_name}")
        self._open(self.direction_page)
        self._request(self.direction_page, "Chargement des directions...",
                      partial(idfm.find_directions, stop.stop_id, self._line.line_id),
                      self._show_directions)

    def _show_directions(self, result: tuple):
        """result = (stop_area_id, stop_name, [(destination, direction_ref)])"""
        stop_area_id, stop_name, directions = result
        stop_name = stop_name or self._stop.stop_name

        def button(text, name, direction="", destination="", label=""):
            btn = QPushButton(text.replace("&", "&&"))
            btn.setObjectName(name)
            btn.clicked.connect(lambda: self.favourite_added.emit(Favourite(
                stop_area_id=stop_area_id, stop_name=stop_name,
                line_id=self._line.line_id, line_name=self._line.line_name,
                line_color=self._line.line_color,
                line_text_color=self._line.line_text_color,
                direction=direction, destination_name=destination,
                direction_label=label)))
            return btn

        # Vehicles whose destination is this very stop are arriving here
        by_direction = {}
        for destination, ref in directions:
            if not is_same_place(self._stop.stop_name, destination):
                by_direction.setdefault(ref, []).append(destination)

        rows = []
        for ref, destinations in by_direction.items():
            rows += [button(f"→  {d}", "directionBtn", ref, d) for d in destinations]
            if ref and len(destinations) > 1:
                # Whatever the branch, or a train ending its run early
                label = ", ".join(destinations)
                rows.append(button(f"→  Tous dans ce sens ({label})", "directionBtn",
                                   ref, label=label))
        if not rows:
            rows = [make_placeholder("Aucune direction annoncée en ce moment"),
                    button("Ajouter sans filtrer la direction", "addFavBtn")]
        self.direction_page.show_rows(rows, if_empty="")

    # ── Rows ──

    def _line_row(self, line: LineAtStop, on_tap):
        """Badge, then what tells apart the lines sharing a number: their
        network, and their long name when they have one."""
        row = TappableFrame()
        row.setObjectName("resultItem")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(10, 2, 10, 2)
        layout.setSpacing(12)
        layout.addWidget(make_line_badge(
            line.line_name, line.line_color, line.line_text_color,
            width=64, font_px=16, padding_px=4))
        details = [text for text in (line.network, line.long_name)
                   if text and text != line.line_name]
        mode = TRANSPORT_MODE_LABELS.get(line.mode, line.mode)
        layout.addWidget(make_label(" · ".join(details) or f"{mode} {line.line_name}".strip(),
                                    "resultTitle"), stretch=1)
        row.tapped.connect(partial(on_tap, line))
        return row

    def _result_row(self, title: str, subtitle: str, on_tap):
        row = TappableFrame()
        row.setObjectName("resultItem")
        layout = QVBoxLayout(row)
        layout.setContentsMargins(10, 2, 10, 2)
        layout.setSpacing(2)
        layout.addWidget(make_label(title, "resultTitle"))
        if subtitle:
            layout.addWidget(make_label(subtitle, "resultSubtitle"))
        row.tapped.connect(on_tap)
        return row
