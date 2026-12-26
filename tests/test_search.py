"""Search screen: both flows, navigation, errors."""

from unittest.mock import patch

import pytest
from PyQt5.QtWidgets import QPushButton

import idfm
from helpers import button, texts
from models import LineAtStop, StopAreaMatch, StopOnLine
from widgets import SearchScreen

BUS = LineAtStop("C1", "259", "bus", "3C91DC", "FFFFFF", network="Mantois")
RER = LineAtStop("C2", "B", "rail")
STOPS = [StopOnLine("Gare de l'Est", "s1"), StopOnLine("Porte Dorée", "s2")]
MATCH = StopAreaMatch("Châtelet", "Paris", {"C1": "s1", "C2": "s2"})
DIRECTIONS = ("100", "Gare de l'Est", [("A", "Aller"), ("B", "Aller"), ("C", "Retour")])


@pytest.fixture
def api():
    with patch.multiple(
            idfm,
            search_lines=lambda q, mode: idfm.SearchResults([BUS]),
            stops_on_line=lambda line_id: STOPS,
            search_stops=lambda q: idfm.SearchResults([MATCH]),
            lines_by_id=lambda ids: [BUS, RER],
            find_directions=lambda stop_id, line_id: DIRECTIONS):
        yield


@pytest.fixture
def screen(runner, api):
    screen = SearchScreen(runner.run)
    screen.runner = runner
    screen.added = []
    screen.favourite_added.connect(screen.added.append)
    return screen


def type_text(screen, page, text):
    page.input.setText(text)
    assert screen._typing_timer.isActive()
    screen._typing_timer.stop()
    screen._typing_timer.timeout.emit()
    screen.runner.finish_all()


def page(screen):
    return screen.stack.currentWidget()


def to_directions(screen):
    screen._on_mode_selected("bus")
    screen._on_line_selected(BUS)
    screen._on_stop_selected(STOPS[0])
    screen.runner.finish_all()


class TestLineFirst:
    def test_whole_flow(self, screen):
        screen._on_mode_selected("bus")
        assert page(screen) is screen.line_page
        assert "Recherche..." in texts(page(screen))
        screen.runner.finish_all()
        assert {"Bus", "259", "Mantois"} <= set(texts(page(screen)))

        screen._on_line_selected(BUS)
        screen.runner.finish_all()
        assert {"Gare de l'Est", "Porte Dorée"} <= set(texts(page(screen)))

        screen._on_stop_selected(STOPS[0])
        screen.runner.finish_all()
        button(page(screen), "→  A").click()
        [fav] = screen.added
        assert (fav.stop_area_id, fav.line_id, fav.direction, fav.destination_name) == (
            "100", "C1", "Aller", "A")
        assert (fav.line_name, fav.line_color) == ("259", "3C91DC")

    def test_typing_keeps_the_page_and_searches_after_a_pause(self, screen):
        screen._on_mode_selected("bus")
        with patch.object(idfm, "search_lines",
                          return_value=idfm.SearchResults([])) as search:
            type_text(screen, screen.line_page, "9")
        search.assert_called_once_with("9", "bus")
        assert page(screen) is screen.line_page
        assert "Aucun résultat" in texts(page(screen))

    def test_truncated_list_says_so(self, screen):
        with patch.object(idfm, "search_lines",
                          return_value=idfm.SearchResults([BUS], truncated=True)):
            screen._on_mode_selected("bus")
            screen.runner.finish_all()
        assert "Liste incomplète : précisez le numéro" in texts(page(screen))

    def test_same_number_lines_can_be_told_apart(self, screen):
        lines = [LineAtStop("1", "10", "bus", network="Mobi", long_name="Gare - Lac"),
                 LineAtStop("2", "10", "bus", long_name="10")]
        with patch.object(idfm, "search_lines", return_value=idfm.SearchResults(lines)):
            screen._on_mode_selected("bus")
            screen.runner.finish_all()
        assert {"Mobi · Gare - Lac", "Bus 10"} <= set(texts(page(screen)))

    def test_stop_filter_ignores_accents(self, screen):
        screen._on_line_selected(BUS)
        screen.stop_page.input.setText("doree")  # before the stops are there
        assert "Chargement des arrêts..." in texts(page(screen))
        screen.runner.finish_all()
        shown = texts(page(screen))
        assert "Porte Dorée" in shown and "Gare de l'Est" not in shown
        screen.stop_page.input.setText("zzz")
        assert "Aucun arrêt trouvé" in texts(page(screen))


class TestStopFirst:
    def test_whole_flow(self, screen):
        screen._open_stop_search()
        type_text(screen, screen.stop_search_page, "chat")
        assert page(screen) is screen.stop_search_page  # still typing there
        assert {"Châtelet", "Paris"} <= set(texts(page(screen)))
        screen._on_stop_area_selected(MATCH)
        screen.runner.finish_all()
        assert {"259", "B"} <= set(texts(page(screen)))
        with patch.object(idfm, "find_directions", return_value=DIRECTIONS) as find:
            screen._on_line_at_stop_selected(MATCH, RER)
            screen.runner.finish_all()
        find.assert_called_once_with("s2", "C2")

    def test_one_letter_is_too_short(self, screen):
        screen._open_stop_search()
        type_text(screen, screen.stop_search_page, "c")
        assert "Châtelet" not in texts(page(screen))


class TestDirections:
    def test_whole_direction(self, screen):
        to_directions(screen)
        labels = [b.text() for b in page(screen).findChildren(QPushButton)
                  if b.objectName() == "directionBtn"]
        assert labels == ["→  A", "→  B", "→  Tous dans ce sens (A, B)", "→  C"]
        button(page(screen), "Tous").click()
        [fav] = screen.added
        assert (fav.direction, fav.destination_name, fav.direction_label) == (
            "Aller", "", "A, B")

    def test_own_terminus_is_left_out_but_not_similar_names(self, screen):
        found = ("1", "Mairie", [("Mairie", "Aller"), ("Mairie de Montreuil", "Retour")])
        with patch.object(idfm, "find_directions", return_value=found):
            screen._line = BUS
            screen._on_stop_selected(StopOnLine("Mairie", "s"))
            screen.runner.finish_all()
        labels = [b.text() for b in page(screen).findChildren(QPushButton)
                  if b.objectName() == "directionBtn"]
        assert labels == ["→  Mairie de Montreuil"]

    def test_none_announced(self, screen):
        with patch.object(idfm, "find_directions", return_value=("100", "", [])):
            to_directions(screen)
        button(page(screen), "Ajouter sans filtrer").click()
        [fav] = screen.added
        assert (fav.stop_name, fav.direction, fav.destination_name) == (
            "Gare de l'Est", "", "")


class TestRequests:
    def test_error_can_be_retried(self, screen):
        with patch.object(idfm, "stops_on_line", side_effect=[
                idfm.IdfmError("Pas de connexion réseau"), STOPS]):
            screen._on_line_selected(BUS)
            screen.runner.finish_all()
        assert "Pas de connexion réseau" in texts(page(screen))
        button(page(screen), "Réessayer").click()
        screen.runner.finish_all()
        assert "Porte Dorée" in texts(page(screen))
        assert page(screen).retry_btn.isHidden()

    def test_answer_to_an_earlier_step_is_dropped(self, screen):
        screen._on_line_selected(BUS)
        screen._go_back()
        with patch.object(idfm, "stops_on_line", return_value=[]):
            screen._on_line_selected(RER)
            screen.runner.finish(1)
        screen.runner.finish_all()  # the stops of the first line, late
        assert "Aucun arrêt trouvé" in texts(page(screen))

    def test_answer_outdated_by_typing_is_dropped(self, screen):
        screen._on_mode_selected("bus")
        screen.line_page.input.setText("9")
        screen.runner.finish_all()
        assert "259" not in texts(page(screen))

    def test_page_left_while_loading_loads_on_return(self, screen):
        screen._on_mode_selected("bus")
        screen.runner.finish_all()
        screen.line_page.input.setText("25")  # tapped a line before the pause ended
        screen._on_line_selected(BUS)
        screen._go_back()
        screen.runner.finish_all()
        assert "259" in texts(page(screen))
        assert "Recherche..." not in texts(page(screen))


class TestNavigation:
    def test_back_follows_the_way_in(self, screen):
        home = []
        screen.back_to_home.connect(lambda: home.append(1))
        to_directions(screen)
        seen = []
        while not home:
            screen._go_back()
            seen.append(page(screen))
        assert seen[:3] == [screen.stop_page, screen.line_page, screen.start_page]

    def test_reset(self, screen):
        to_directions(screen)
        screen.line_page.input.setText("12")
        screen.reset()
        assert page(screen) is screen.start_page
        assert screen.line_page.input.text() == ""
        assert not screen._typing_timer.isActive()  # clearing is not typing
