"""LiveData: when departures are fetched, and what becomes of failures."""

import time
from unittest.mock import patch

import pytest

import idfm
import live
from helpers import make_departure, make_favourite
from live import LiveData


@pytest.fixture
def data(runner, day):
    data = LiveData(runner.run, [make_favourite(1), make_favourite(2)])
    data.runner = runner
    data.statuses = []
    data.status.connect(lambda *status: data.statuses.append(status))
    yield data
    data.stop()


def answer(*favourites, error="", answered=True):
    return idfm.DepartureUpdate({f.key: [make_departure()] for f in favourites},
                                error, answered)


OFFLINE = idfm.DepartureUpdate(error="Pas de connexion réseau")
REFUSED = idfm.DepartureUpdate(error="Clé API invalide", server_answered=True)


def refresh(data, update):
    with patch.object(idfm, "fetch_departures", return_value=update):
        data.refresh()
        data.runner.finish_all()


def later(seconds):
    return patch("time.monotonic", return_value=time.monotonic() + seconds)


def test_success(data):
    refresh(data, answer(*data.favourites))
    assert set(data.departures) == {f.key for f in data.favourites}
    assert data.stale_keys == set()
    assert data.statuses[-1][0].startswith("Mis à jour à")
    assert data.next_refresh_text() in ("MàJ dans 1:00", "MàJ dans 0:59")


def test_failed_stop_keeps_its_departures_flagged_stale(data):
    a, b = data.favourites
    refresh(data, answer(a, b))
    refresh(data, answer(a, error="Erreur serveur (500)"))
    assert b.key in data.departures
    assert data.stale_keys == {b.key}
    assert not data.retry_timer.isActive()


def test_total_failure_retries_quickly_then_backs_off(data):
    delays = []
    for _ in range(5):
        refresh(data, OFFLINE)
        delays.append(data.retry_timer.interval() // 1000 if data.retry_timer.isActive() else None)
    assert delays == [5, 10, 20, 40, None]
    assert data.statuses[-1] == ("Pas de connexion réseau", True)
    refresh(data, answer(*data.favourites))
    refresh(data, OFFLINE)
    assert data.retry_timer.interval() == 5000


def test_unexpected_failure_is_like_any_other(data):
    with patch.object(idfm, "fetch_departures", side_effect=ValueError("x")):
        data.refresh()
        data.runner.finish_all()
    assert data.retry_timer.isActive()


def test_one_fetch_at_a_time_unless_forced_or_stuck(data):
    data.refresh()
    data.refresh()
    assert len(data.runner.pending) == 1
    data.refresh(force=True)
    assert len(data.runner.pending) == 2
    with later(live.STALL_SECONDS + 1):
        data.refresh()
    assert len(data.runner.pending) == 3


def test_late_results_of_a_superseded_fetch_are_ignored(data):
    data.refresh()
    data.refresh(force=True)
    with patch.object(idfm, "fetch_departures", return_value=answer(data.favourites[0])):
        data.runner.finish(0)
    assert data.departures == {}


def test_no_automatic_refresh_at_night(data):
    with patch("live.is_night", return_value=True):
        data._auto_refresh()
        data.refresh_traffic()
        assert data.next_refresh_text() == "Pause nocturne"
    assert data.runner.pending == []


def test_nothing_to_fetch(data):
    data.favourites.clear()
    data.refresh_all()
    assert data.runner.pending == [] and data.next_refresh_text() == ""


def test_sleep_slows_down_and_waking_catches_up(data):
    data.set_asleep(True)
    assert data.refresh_timer.interval() == live.SLEEP_REFRESH_MS
    assert not data.traffic_timer.isActive()
    refresh(data, OFFLINE)
    assert not data.retry_timer.isActive()
    refresh(data, answer(*data.favourites))
    assert data.departures
    data.set_asleep(False)
    assert data.refresh_timer.interval() == live.REFRESH_MS
    assert len(data.runner.pending) == 2  # departures, traffic


class TestRestart:
    def test_after_a_long_silence_only(self, data):
        refresh(data, OFFLINE)
        assert not data.needs_restart()
        with later(live.RESTART_AFTER_SECONDS + 5):
            refresh(data, OFFLINE)
            assert data.needs_restart()
            refresh(data, answer(*data.favourites))
            assert not data.needs_restart()

    def test_not_for_a_refused_key(self, data):
        """Restarting every 15 min would not make the key valid."""
        with later(live.RESTART_AFTER_SECONDS + 5):
            refresh(data, REFUSED)
            assert not data.needs_restart()

    def test_not_while_asleep(self, data):
        data.set_asleep(True)
        with later(live.RESTART_AFTER_SECONDS + 5):
            assert not data.needs_restart()
            data.set_asleep(False)
            assert not data.needs_restart()  # the silence starts on waking


def test_traffic(data):
    with patch.object(idfm, "fetch_traffic", return_value={"L1": ["Panne"], "L2": []}):
        data.refresh_traffic()
        data.refresh_traffic()  # already running
        assert len(data.runner.pending) == 1
        data.runner.finish_all()
    assert data.traffic == {"L1": ["Panne"]}
    with patch.object(idfm, "fetch_traffic", side_effect=ValueError("x")):
        data.refresh_traffic()
        data.runner.finish_all()
    assert data.traffic == {}
