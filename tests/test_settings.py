"""Settings screen."""

from unittest.mock import patch

import pytest
from PyQt5.QtWidgets import QLineEdit

import system
from helpers import texts
from models import UserError
from widgets import SettingsScreen

NETWORKS = [
    {"ssid": "Maison", "signal": 70, "security": "WPA2", "in_use": True},
    {"ssid": "Voisin", "signal": 40, "security": "WPA2", "in_use": False},
    {"ssid": "Cafe", "signal": 30, "security": "", "in_use": False}]


@pytest.fixture
def screen(runner):
    with patch.multiple(system, current_wifi=lambda: "Maison",
                        scan_wifi=lambda: NETWORKS, app_version=lambda: "abc 2026"):
        screen = SettingsScreen(runner.run)
        screen.runner = runner
        yield screen


def test_main_page(screen):
    screen.open()
    screen.runner.finish_all()
    assert screen.wifi_row_status.text() == "Connecté · Maison"
    assert "Version abc 2026" in texts(screen)


@pytest.mark.parametrize("outcome, text", [
    ({"return_value": ""}, "Non connecté"),
    ({"side_effect": UserError("x")}, "Non disponible")])
def test_no_wifi(screen, outcome, text):
    with patch.object(system, "current_wifi", **outcome):
        screen.open()
        screen.runner.finish_all()
    assert screen.wifi_row_status.text() == text


def test_wifi_list_and_connection(screen):
    screen._open_wifi()
    screen.runner.finish_all()
    assert {"Maison", "Voisin", "Cafe", "Connecté"} <= set(texts(screen))
    screen._on_wifi_selected(NETWORKS[1])
    assert not screen.wifi_pw_bar.isHidden()
    screen.wifi_pw_input.setText("faux")
    with patch.object(system, "connect_wifi",
                      side_effect=UserError("Mot de passe refusé")) as connect:
        screen.wifi_connect_btn.click()
        screen.runner.finish_all()
    connect.assert_called_once_with("Voisin", "faux")
    assert screen.wifi_status.text() == "Mot de passe refusé"
    assert not screen.wifi_pw_bar.isHidden()  # to try again


def test_open_network_needs_no_password(screen):
    with patch.object(system, "connect_wifi") as connect:
        screen._on_wifi_selected(NETWORKS[2])
        screen.runner.finish_all()
    connect.assert_called_once_with("Cafe", "")


def test_failed_scan(screen):
    with patch.object(system, "scan_wifi", side_effect=UserError("Échec")):
        screen._scan_wifi()
        screen.runner.finish_all()
    assert screen.wifi_status.text() == "Échec"
    assert "Aucun réseau trouvé" not in texts(screen)


def test_password_can_be_shown(screen):
    screen._on_wifi_selected(NETWORKS[1])
    screen.wifi_pw_show_btn.click()
    assert screen.wifi_pw_input.echoMode() == QLineEdit.Normal
    # Hidden again for the next network
    screen._on_wifi_selected(NETWORKS[1])
    assert screen.wifi_pw_input.echoMode() == QLineEdit.Password


def test_options_cycle(screen):
    got = []
    screen.theme_changed.connect(got.append)
    screen.evening_brightness_changed.connect(got.append)
    screen.sleep_delay_changed.connect(got.append)
    screen._toggle_theme()
    screen._cycle_dim()
    screen._cycle_sleep()
    assert got[0] == "light"
    assert isinstance(got[1], int) and isinstance(got[2], int)
    assert len(got) == 3


def test_update(screen):
    done = []
    screen.update_installed.connect(lambda: done.append(1))
    for outcome, text, installed in (
            ({"return_value": False}, "Déjà à jour", 0),
            ({"side_effect": UserError("Erreur de mise à jour")}, "Erreur de mise à jour", 0),
            ({"return_value": True}, "Mise à jour installée, redémarrage...", 1)):
        with patch.object(system, "update_app", **outcome):
            screen._check_update()
            screen._check_update()  # impatient second tap
            assert len(screen.runner.pending) == 1
            screen.runner.finish_all()
        assert screen.update_value.text() == text
        assert len(done) == installed
