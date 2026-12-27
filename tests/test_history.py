"""Heating history: what Home Assistant recorded, and its charts."""

import time
from unittest.mock import patch

import pytest

import ha
from helpers import json_response, make_radiator, texts
from models import HeatingPoint
from widgets import HeatingScreen
from widgets.history import HistoryView, TemperatureChart, format_duration


def state(when, mode="heat", current=19.0, target=20.0, action="idle"):
    """As recorded; timestamps in the format Home Assistant answers with."""
    return {"entity_id": "climate.salon", "state": mode,
            "last_updated": f"2026-12-27T{when}.123456+00:00",
            "attributes": {"current_temperature": current, "temperature": target,
                           "hvac_action": action}}


NINE = 1798362000.0  # 2026-12-27 09:00 UTC


def parse(*states):
    return [(round((p.time - NINE) / 60), p.temperature, p.target, p.heating)
            for p in ha.parse_history(list(states), NINE)]


class TestParsing:
    def test_points(self):
        assert parse(
            state("08:00:00"),  # already so when the period begins
            state("09:10:00", action="heating"),
            state("09:20:00", action="heating"),  # nothing shown has changed
            state("09:30:00", current=20.5),
        ) == [(0, 19.0, 20.0, False), (10, 19.0, 20.0, True), (30, 20.5, 20.0, False)]

    def test_off_has_no_target_and_unavailable_nothing(self):
        assert parse(state("09:00:00", mode="off", action="heating"),
                     state("09:10:00", mode="unavailable")) == [
            (0, 19.0, None, False), (10, None, None, False)]

    def test_odd_data(self):
        assert parse({"state": "heat"}, {"last_updated": "?"}) == []


class TestRoom:
    A = [HeatingPoint(0, 18.0, 20.0, False), HeatingPoint(100, 19.0, 20.0, True),
         HeatingPoint(200, 19.0, 21.0, False)]
    B = [HeatingPoint(0, 20.0, 20.0, False), HeatingPoint(150, None, None, False)]

    def test_combined(self):
        assert ha.combine_history([self.A, self.B]) == [
            HeatingPoint(0, 19.0, 20.0, False), HeatingPoint(100, 19.5, 20.0, True),
            HeatingPoint(150, 19.0, 20.0, True), HeatingPoint(200, 19.0, 21.0, False)]

    def test_targets_that_differ_are_left_out(self):
        other = [HeatingPoint(0, 20.0, 17.0, False)]
        assert ha.combine_history([self.A, other])[0].target is None

    def test_heating_time(self):
        assert ha.heating_seconds(self.A, 500) == 100
        assert ha.heating_seconds(self.A[:2], 500) == 400  # still heating

    def test_fetch(self):
        with patch("ha.HA_TOKEN", "token"), patch(
                "requests.request", return_value=json_response([[state("09:00:00")]])) as get:
            history = ha.fetch_histories(
                {"Salon": ["climate.salon"], "Neuf": ["climate.neuf"]}, 24)
        assert list(history) == ["Salon"]
        assert get.call_args.kwargs["params"]["filter_entity_id"] == "climate.salon,climate.neuf"


def make_chart(points, hours=24):
    chart = TemperatureChart(points, NINE - hours * 3600, NINE, 120)
    chart.resize(700, 120)
    return chart


class TestChart:
    def test_line_breaks_while_unreachable(self):
        chart = make_chart([HeatingPoint(NINE - 900, 19.0), HeatingPoint(NINE - 600),
                            HeatingPoint(NINE - 300, 20.0)])
        assert chart.lines() == [[(NINE - 900, 19.0), (NINE - 600, 19.0)],
                                 [(NINE - 300, 20.0), (NINE, 20.0)]]

    @pytest.mark.parametrize("low, high", [(19.0, 19.1), (18.0, 21.0), (4.0, 28.0)])
    def test_degrees_are_whole_and_not_crowded(self, low, high):
        ticks = make_chart([HeatingPoint(NINE - 9, low), HeatingPoint(NINE - 5, high)]
                           ).degree_ticks()
        assert 1 <= len(ticks) <= 4 and all(isinstance(t, int) for t in ticks)

    def test_time_axis(self):
        day = [label for _, label in make_chart([]).time_ticks()]
        assert len(day) in (4, 5) and "18 h" in day
        week = [label for _, label in make_chart([], 168).time_ticks()]
        assert len(week) == 7 and "dim. 27" in week

    def test_draws_anything(self):
        for points in ([], [HeatingPoint(NINE - 60)], TestRoom.A,
                       [HeatingPoint(NINE - 60, 19.0, 20.0, True)]):
            chart = make_chart(points)
            chart.pick(350)
            assert not chart.grab().isNull()

    def test_tap_picks_the_moment(self):
        chart, got = make_chart([HeatingPoint(NINE - 3600, 19.0), HeatingPoint(NINE - 60, 21.0)]), []
        chart.picked.connect(got.append)
        chart.pick(5000)
        chart.pick(-10)  # before the first record
        assert got[0][1].temperature == 21.0 and got[1] is None


def test_duration():
    assert [format_duration(s) for s in (0, 1500, 3570, 19200)] == [
        "0 min", "25 min", "1 h 00", "5 h 20"]


class TestView:
    @pytest.fixture
    def view(self):
        view = HistoryView()
        view.requests = []
        view.requested.connect(lambda *request: view.requests.append(request))
        view.open({"Salon": ["climate.salon"]})
        return view

    def _points(self):
        return {"Salon": [HeatingPoint(time.time() - 1200, 19.4, 20.0, True)]}

    def test_shows_the_answer(self, view):
        assert view.requests == [({"Salon": ["climate.salon"]}, 24)]
        assert "Chargement..." in texts(view)
        view.show_history(*view.requests[0], self._points())
        assert {"Salon", "Chauffe : 20 min"} <= set(texts(view))
        view.results.itemAt(0).widget().chart.pick(5000)
        assert any("19,4 °C  ·  consigne 20,0 °C  ·  chauffe" in t for t in texts(view))

    def test_answer_for_another_period_is_dropped(self, view):
        view.period_btns[168].click()
        view.show_history(*view.requests[0], self._points())
        view.show_error(*view.requests[0], "Historique indisponible")
        assert "Chargement..." in texts(view)
        view.show_error(*view.requests[1], "Historique indisponible")
        assert "Historique indisponible" in texts(view)

    def test_nothing_recorded_yet(self, view):
        view.show_history(*view.requests[0], {})
        assert "Pas encore d'historique" in texts(view)


class TestScreen:
    RADIATORS = [make_radiator(entity_id="climate.a", name="Fenêtre", room="Salon"),
                 make_radiator(entity_id="climate.b", name="Porte", room="Salon"),
                 make_radiator(entity_id="climate.c", name="Lit", room="Chambre")]

    def test_by_room_then_by_radiator(self):
        screen, asked = HeatingScreen(), []
        screen.history_requested.connect(lambda subjects, hours: asked.append(subjects))
        assert screen.history_btn.isHidden() or not screen.cards
        screen.show_radiators(self.RADIATORS)
        screen.history_btn.click()
        assert asked[-1] == {"Chambre": ["climate.c"], "Salon": ["climate.a", "climate.b"]}
        screen.show_radiators(self.RADIATORS)  # the regular refresh
        assert not screen.history.isHidden() and screen.rooms_scroll.isHidden()
        screen._on_back()
        assert screen.history.isHidden() and not screen.rooms_scroll.isHidden()
        screen._open_room("Salon")
        screen.history_btn.click()
        assert asked[-1] == {"Fenêtre": ["climate.a"], "Porte": ["climate.b"]}
        assert screen.title_label.text() == "Historique · Salon"
        screen._on_back()
        assert not screen.scroll.isHidden()  # back in the room

    def test_reopens_on_the_radiators(self):
        screen = HeatingScreen()
        screen.show_radiators(self.RADIATORS)
        screen.history_btn.click()
        screen.show_loading()
        assert screen.history.isHidden()


@pytest.mark.parametrize("outcome, text", [
    ({"return_value": {}}, "Pas encore d'historique"),
    ({"side_effect": ha.HAError(ha.ERROR, "x")}, "Historique indisponible")])
def test_main_window_fetches_it(window, outcome, text):
    window.heating.show_radiators(TestScreen.RADIATORS)
    with patch.object(ha, "fetch_histories", **outcome):
        window.heating.history_btn.click()
        window.tasks.finish_all()
    assert text in texts(window.heating.history)
