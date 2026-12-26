"""Sleep mode and evening dimming."""

import time
from datetime import datetime
from unittest.mock import patch

import pytest

import sleep
from models import AppSettings
from sleep import SleepController


@pytest.fixture
def night(day):
    with patch("sleep.is_night", return_value=True) as is_night:
        yield is_night


@pytest.fixture(autouse=True)
def backlight():
    calls = []
    with patch("system.set_backlight_power", lambda on: calls.append(on)), \
            patch("system.set_backlight_level", lambda pct: calls.append(pct)):
        yield calls


def idle(controller, minutes, on_home=True):
    controller.asleep = False
    with patch("time.monotonic", return_value=time.monotonic() + minutes * 60):
        controller.sleep_if_idle(on_home)
    return controller.asleep


@pytest.mark.parametrize("hour, night, evening", [
    (1, False, True), (2, True, True), (5, False, True), (7, False, False), (21, False, True)])
def test_hours(hour, night, evening):
    with patch("sleep.datetime") as clock:
        clock.now.return_value = datetime(2026, 1, 1, hour)
        assert (sleep.is_night(), sleep.is_evening()) == (night, evening)


def test_by_day(day):
    controller = SleepController(AppSettings(sleep_delay_minutes=10))
    assert not idle(controller, 9)
    assert idle(controller, 11)
    assert not idle(controller, 11, on_home=False)
    assert not idle(SleepController(AppSettings(sleep_delay_minutes=0)), 600)


def test_by_night_even_when_disabled_or_on_another_screen(night):
    for delay in (0, 10):
        controller = SleepController(AppSettings(sleep_delay_minutes=delay))
        assert not idle(controller, 1)
        assert idle(controller, 3, on_home=False)


def test_wall_clock_jump_is_not_idle_time(day):
    controller = SleepController(AppSettings(sleep_delay_minutes=5))
    with patch("time.time", return_value=time.time() + 86400):
        controller.sleep_if_idle(on_home=True)
    assert not controller.asleep


def test_morning_wakes_only_an_always_on_display(night):
    for delay, asleep in ((0, False), (10, True)):
        night.return_value = True
        controller = SleepController(AppSettings(sleep_delay_minutes=delay))
        controller.sleep()
        controller.check_clock()
        assert controller.asleep
        night.return_value = False
        controller.check_clock()
        assert controller.asleep is asleep


def test_tap_during_the_night(night):
    controller = SleepController(AppSettings(sleep_delay_minutes=0))
    controller.sleep()
    controller.wake()
    controller.check_clock()
    controller.sleep_if_idle(on_home=True)
    assert not controller.asleep


def test_backlight(day, backlight):
    controller = SleepController(AppSettings(evening_brightness=40))
    assert backlight == [True, 100]
    controller.check_clock()
    assert backlight == [True, 100]  # written only on change
    with patch("sleep.is_evening", return_value=True):
        controller.check_clock()
    controller.sleep()
    controller.wake()
    assert backlight[2:] == [40, False, True]
    controller._settings.evening_brightness = 0
    with patch("sleep.is_evening", return_value=True):
        controller.apply_brightness()
    assert backlight[-1] == 5  # never black
