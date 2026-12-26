"""The main window: how the screens, the data and sleep mode fit together."""

import time
from unittest.mock import patch

import pytest

import ha
import idfm
import main
from helpers import make_departure, make_favourite, make_radiator
from models import load_favourites, load_settings


def later(seconds):
    return patch("time.monotonic", return_value=time.monotonic() + seconds)


def shown(window):
    return window.stack.currentWidget()


def names(window):
    return [f.stop_name for f in window.favourites]


def test_starts_on_the_saved_favourites(window):
    assert shown(window) is window.home
    assert [g.favourite.stop_name for g in window.home.groups] == ["Stop 1", "Stop 2"]
    assert (window.width(), window.height()) == (800, 480)
    assert window.tick_timer.isActive() and window.heartbeat_timer.isActive()


def test_live_data_reaches_the_screen(window):
    fav = window.favourites[0]
    window.live.departures = {fav.key: [make_departure(5)]}
    window.live.traffic = {fav.line_id: ["Trafic perturbé"]}
    window.live.stale_keys = {fav.key}
    window.live.changed.emit()
    group = window.home.groups[0]
    assert group.rows[0].countdown_label.text() == "5 min"
    assert "Trafic perturbé" in group.traffic_label.text()
    assert not group.stale_label.isHidden()


class TestFavourites:
    def test_add(self, window):
        window.home.add_btn.click()
        assert shown(window) is window.search
        window.search.favourite_added.emit(make_favourite(3))
        assert shown(window) is window.home
        assert len(load_favourites()) == 3
        assert len(window.tasks.pending) == 2  # departures and traffic, at once
        window.search.favourite_added.emit(make_favourite(3))
        assert len(window.favourites) == 3

    def test_move_keeps_departures_on_screen(self, window):
        fav = window.favourites[0]
        window.live.departures = {fav.key: [make_departure(5)]}
        window.home.move_requested.emit(fav, 1)
        assert names(window) == ["Stop 2", "Stop 1"] == [f.stop_name for f in load_favourites()]
        assert window.home.groups[1].rows[0].countdown_label.text() == "5 min"
        window.home.move_requested.emit(fav, 1)
        assert names(window) == ["Stop 2", "Stop 1"]

    def test_delete_and_undo(self, window):
        window.home.groups[0].delete_btn.click()
        assert names(window) == ["Stop 2"] and len(load_favourites()) == 1
        assert not window.home.undo_bar.isHidden()
        window.home._on_undo()
        assert names(window) == ["Stop 1", "Stop 2"] and len(load_favourites()) == 2
        assert window.home.undo_bar.isHidden()

    def test_undo_after_adding_it_back(self, window):
        fav = window.favourites[0]
        window.home.groups[0].delete_btn.click()
        window.search.favourite_added.emit(fav)
        window.home._on_undo()
        assert names(window) == ["Stop 2", "Stop 1"]


class TestSleep:
    def test_asleep_and_awake(self, window):
        window.home.set_edit_mode(True)
        window.sleep.sleep()
        assert not window.sleep_overlay.isHidden()
        assert not window.tick_timer.isActive()
        assert not window.home.edit_mode  # not left on for the next person
        window.sleep_overlay.tapped.emit()
        assert window.sleep_overlay.isHidden() and window.tick_timer.isActive()
        assert len(window.tasks.pending) == 2

    def test_left_alone_returns_to_departures(self, window):
        window._show_settings()
        with later(main.HEATING_IDLE_RETURN_S + 1):
            window._on_tick()
        assert shown(window) is window.settings_screen
        with later(main.IDLE_RETURN_S + 1):
            window._on_tick()
        assert shown(window) is window.home

    def test_restart_when_the_server_is_silent(self, window):
        with patch.object(main, "QApplication") as app:
            window._on_heartbeat()
            app.instance().exit.assert_not_called()
            with patch.object(window.live, "needs_restart", return_value=True):
                window._on_heartbeat()
            app.instance().exit.assert_called_once_with(1)


class TestSettings:
    def test_saved(self, window):
        window.settings_screen.theme_changed.emit("light")
        window.settings_screen.sleep_delay_changed.emit(30)
        window.settings_screen.evening_brightness_changed.emit(40)
        saved = load_settings()
        assert (saved.theme, saved.sleep_delay_minutes, saved.evening_brightness) == (
            "light", 30, 40)

    def test_new_api_key_is_used_at_once(self, window):
        with patch.object(idfm, "_api_token", "old"):
            window.settings_screen.api_token_saved.emit("new")
            assert idfm.get_api_token() == "new"
        assert len(window.tasks.pending) == 2


def test_keyboard_follows_the_text_fields(window):
    field = window.search.line_page.input
    window._on_focus_changed(None, field)
    assert not window.keyboard.isHidden()
    assert window.search.layout().contentsMargins().bottom() == main.KEYBOARD_HEIGHT
    window._on_focus_changed(field, None)
    assert window.keyboard.isHidden()
    assert window.search.layout().contentsMargins().bottom() == 0


class TestHeating:
    def _open(self, window, **outcome):
        with patch.object(ha, "fetch_radiators", **outcome):
            window._show_heating()
            window.tasks.finish_all()

    def test_button_needs_a_home_assistant(self, make_window):
        for configured in (False, True):
            with patch("ha.is_configured", return_value=configured):
                assert make_window().home.heating_btn.isHidden() is not configured

    def test_polls_only_while_showing(self, window):
        self._open(window, return_value=[make_radiator()])
        assert window.heating_timer.isActive() and window.heating.cards
        window._refresh_heating()
        window._refresh_heating()
        assert len(window.tasks.pending) == 1
        window._show_home()
        assert not window.heating_timer.isActive()

    @pytest.mark.parametrize("error", [
        ha.HAError(ha.ONBOARDING, ""), ha.HAError(ha.UNREACHABLE, "x"), ValueError("x")])
    def test_failure(self, window, error):
        self._open(window, side_effect=error)
        assert not window._heating_running and not window.heating.cards

    def test_command(self, window):
        self._open(window, return_value=[make_radiator()])
        with patch.object(ha, "send_command") as send:
            window.heating.temperature_requested.emit("climate.salon", 21.0)
            window.heating.mode_requested.emit("climate.salon", "heat", 19.0)
            window.tasks.finish_all()
        assert [c.args for c in send.call_args_list] == [
            ("climate.salon", None, 21.0), ("climate.salon", "heat", 19.0)]

    def test_left_alone_or_asleep_returns_to_departures(self, window):
        self._open(window, return_value=[make_radiator()])
        with later(main.HEATING_IDLE_RETURN_S + 1):
            window._on_tick()
        assert shown(window) is window.home
        self._open(window, return_value=[make_radiator()])
        window.sleep.sleep()
        assert shown(window) is window.home


def test_uncaught_exception_is_logged_and_restarts():
    with patch.object(main.log, "critical") as critical, \
            patch.object(main, "QApplication") as app:
        main.log_uncaught(ValueError, ValueError("x"), None)
    critical.assert_called_once()
    app.instance().exit.assert_called_once_with(1)
