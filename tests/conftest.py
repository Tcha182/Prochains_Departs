"""Fixtures. Run with: QT_QPA_PLATFORM=offscreen python -m pytest"""

import gc
import sys
from unittest.mock import patch

import pytest
import requests
from PyQt5.QtWidgets import QApplication

from helpers import ManualRunner, make_favourite

# Needed before any widget is created
_app = QApplication.instance() or QApplication(sys.argv)

# Tests leave windows behind. Letting the garbage collector destroy them at a
# random moment, while a later test builds widgets, crashes Qt now and then
# (access violation on Windows). The process is short-lived: don't collect.
gc.disable()


@pytest.fixture(autouse=True)
def no_network(request):
    """Unit tests never reach a real server: requests fail at once, unless a
    test provides the responses. Live tests are left alone."""
    if request.node.get_closest_marker("live"):
        yield
        return
    offline = requests.ConnectionError("network disabled in tests")
    with patch("requests.get", side_effect=offline), \
            patch("requests.request", side_effect=offline):
        yield


@pytest.fixture
def http_get():
    """The mock behind requests.get."""
    with patch("requests.get") as get:
        yield get


@pytest.fixture
def runner():
    return ManualRunner()


@pytest.fixture
def day():
    """Daytime, whenever the tests run."""
    with patch("live.is_night", return_value=False), \
            patch("sleep.is_night", return_value=False), \
            patch("sleep.is_evening", return_value=False):
        yield


@pytest.fixture
def make_window(tmp_path, day):
    """Builds MainWindows with given favourites, saving to a temp folder."""
    import main
    import models
    windows = []

    def make(favourites=(), **settings):
        models.save_favourites(list(favourites))
        models.save_settings(models.AppSettings(**settings))
        window = main.MainWindow()
        windows.append(window)
        return window

    with patch("models.FAVOURITES_PATH", str(tmp_path / "favourites.json")), \
            patch("models.SETTINGS_PATH", str(tmp_path / "settings.json")), \
            patch("models.ENV_PATH", str(tmp_path / ".env")), \
            patch("system.BACKLIGHTS", str(tmp_path / "backlight" / "*")), \
            patch("main.TaskRunner", ManualRunner):
        yield make
        for window in windows:
            window.close()


@pytest.fixture
def window(make_window):
    return make_window([make_favourite(1), make_favourite(2)])
