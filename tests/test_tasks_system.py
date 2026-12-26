"""Background tasks, and what the app asks of the device."""

import subprocess
import threading
from unittest.mock import MagicMock, patch

import pytest
from PyQt5.QtTest import QTest

import system
from models import UserError
from tasks import TaskRunner


def wait_until(condition, ms=3000):
    for _ in range(ms // 10):
        if condition():
            return
        QTest.qWait(10)
    raise AssertionError("timed out")


class TestTaskRunner:
    def test_works_off_the_ui_thread_and_answers_on_it(self):
        runner, got = TaskRunner(), []
        runner.run(threading.get_ident,
                   lambda *outcome: got.append((*outcome, threading.get_ident())))
        wait_until(lambda: got)
        worker, error, receiver = got[0]
        assert worker != threading.get_ident() == receiver
        assert error is None
        wait_until(lambda: not runner._tasks)

    def test_failures_come_with_a_message(self):
        def refuse():
            raise UserError("Non")

        runner, got = TaskRunner(), []
        runner.run(refuse, lambda result, error: got.append((result, str(error))))
        wait_until(lambda: got)
        runner.run(lambda: 1 / 0, lambda result, error: got.append((result, str(error))))
        wait_until(lambda: len(got) == 2)
        assert got[0] == (None, "Non")
        assert got[1][1].startswith("Erreur inattendue")

    def test_nothing_is_delivered_after_shutdown(self):
        runner, got, go = TaskRunner(), [], threading.Event()
        runner.run(go.wait, lambda *a: got.append(a))
        go.set()
        runner.shutdown()
        runner.run(lambda: 1, lambda *a: got.append(a))
        QTest.qWait(50)
        assert got == []


def completed(stdout="", returncode=0, stderr=""):
    return MagicMock(returncode=returncode, stdout=stdout, stderr=stderr)


@pytest.fixture
def command():
    with patch("system.subprocess.run") as run:
        yield run


class TestWiFi:
    def test_scan(self, command):
        command.return_value = completed(
            ":Voisin:90:WPA2\n:Maison\\: 5G:80:WPA2\n*:Maison\\: 5G:40:WPA2\n"
            ":Cafe:95:\n::50:WPA2\n")
        assert [(n["ssid"], n["signal"], n["security"], n["in_use"])
                for n in system.scan_wifi()] == [
            ("Maison: 5G", 40, "WPA2", True),  # in use, though another is stronger
            ("Cafe", 95, "", False), ("Voisin", 90, "WPA2", False)]

    def test_current_network(self, command):
        command.return_value = completed(":Autre\n*:Maison\n")
        assert system.current_wifi() == "Maison"
        command.return_value = completed(":Autre\n")
        assert system.current_wifi() == ""

    @pytest.mark.parametrize("outcome", [
        FileNotFoundError(), subprocess.TimeoutExpired("nmcli", 1), completed(returncode=1)])
    def test_failed_scan_is_an_error_not_an_empty_list(self, command, outcome):
        command.side_effect = [outcome]
        with pytest.raises(UserError):
            system.scan_wifi()

    def test_connect(self, command):
        command.return_value = completed()
        system.connect_wifi("Maison", "s3cret")
        assert command.call_args.args[0][-3:] == ["Maison", "password", "s3cret"]
        system.connect_wifi("Cafe")
        assert "password" not in command.call_args.args[0]
        command.return_value = completed(
            returncode=4, stderr="Error: Secrets were required, but not provided.")
        with pytest.raises(UserError, match="Mot de passe refusé"):
            system.connect_wifi("Maison", "faux")


class TestAppUpdate:
    @pytest.mark.parametrize("after, updated", [("aaa", False), ("bbb", True)])
    def test_tells_whether_the_code_changed(self, command, after, updated):
        command.side_effect = [completed("aaa\n"), completed(), completed(after)]
        assert system.update_app() is updated
        assert command.call_args_list[1].args[0][-1] == "--code-only"

    def test_failure(self, command):
        command.return_value = completed(returncode=1)
        with pytest.raises(UserError, match="mise à jour"):
            system.update_app()


def test_backlight(tmp_path):
    (tmp_path / "bl").mkdir()
    (tmp_path / "bl" / "max_brightness").write_text("200\n")
    with patch("system.BACKLIGHTS", str(tmp_path / "*")):
        system.set_backlight_level(40)
        system.set_backlight_power(False)
    assert (tmp_path / "bl" / "brightness").read_text() == "80"
    assert (tmp_path / "bl" / "bl_power").read_text() == "1"
