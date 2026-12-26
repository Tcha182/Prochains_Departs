"""Home Assistant client and heating screen."""

import json
import os
import time
from unittest.mock import MagicMock, patch

import pytest

import ha
from helpers import make_radiator
from widgets import HeatingScreen, RadiatorCard
from widgets.heating import group_by_room, room_summary


def climate_state(entity_id="climate.salon", state="heat", name="Salon",
                  current=19.5, target=20.0, action="idle",
                  modes=("heat", "auto", "off")):
    return {
        "entity_id": entity_id, "state": state,
        "attributes": {
            "friendly_name": name, "hvac_modes": list(modes),
            "min_temp": 4.0, "max_temp": 35.0, "target_temp_step": 0.5,
            "current_temperature": current, "temperature": target,
            "hvac_action": action,
        },
    }


_to_json = json.dumps  # a parameter hides the module below


class FakeHomeAssistant:
    """Stands in for requests.request: just enough of Home Assistant's
    auth and REST API, behaving as the real one was observed to."""

    def __init__(self, users=("user-1",), bypass=True, provider=True):
        self.users = list(users)
        self.bypass = bypass
        self.provider = provider
        self.refresh_tokens = set()
        self.access_tokens = set()
        self.states = [climate_state()]
        self.rooms = {}  # {entity_id: area name}, None to fail the lookup
        self.calls = []  # (method, path)
        self.services = []  # (path, json)
        self._n = 0

    def _resp(self, status, payload=None):
        resp = MagicMock()
        resp.status_code = status
        resp.json.return_value = payload
        return resp

    def _issue(self, with_refresh):
        self._n += 1
        access = f"access-{self._n}"
        self.access_tokens.add(access)
        payload = {"access_token": access, "expires_in": 1800}
        if with_refresh:
            payload["refresh_token"] = f"refresh-{self._n}"
            self.refresh_tokens.add(payload["refresh_token"])
        return self._resp(200, payload)

    def __call__(self, method, url, headers=None, timeout=None, json=None,
                 data=None):
        path = url.replace(ha.HA_URL, "")
        self.calls.append((method, path))
        if path == "/auth/login_flow":
            if not self.provider:
                return self._resp(500)
            if self.bypass and len(self.users) == 1:
                return self._resp(200, {"type": "create_entry", "result": "code"})
            return self._resp(200, {
                "type": "form", "flow_id": "flow-1", "step_id": "init",
                "data_schema": [{"type": "select", "name": "user",
                                 "options": [[u, u] for u in self.users]}]})
        if path == "/auth/login_flow/flow-1":
            assert json["user"] in self.users
            return self._resp(200, {"type": "create_entry", "result": "code"})
        if path == "/auth/token":
            if data["grant_type"] == "authorization_code":
                return self._issue(with_refresh=True)
            if data["refresh_token"] in self.refresh_tokens:
                return self._issue(with_refresh=False)
            return self._resp(400, {"error": "invalid_grant"})
        token = (headers or {}).get("Authorization", "").replace("Bearer ", "")
        if token not in self.access_tokens:
            return self._resp(401)
        if path == "/api/states":
            return self._resp(200, self.states)
        if path == "/api/template":
            if self.rooms is None:
                return self._resp(500)
            resp = self._resp(200)
            resp.text = _to_json(self.rooms)
            return resp
        if path.startswith("/api/services/"):
            self.services.append((path, json))
            return self._resp(200, [])
        return self._resp(404)

    def count(self, path):
        return sum(1 for _, p in self.calls if p == path)


@pytest.fixture
def fake_ha(tmp_path):
    """A fake Home Assistant, with the app's sign-in state starting empty."""
    server = FakeHomeAssistant()
    ha._forget_access_token()
    with patch("ha.requests.request", side_effect=server), \
            patch("ha.AUTH_PATH", str(tmp_path / "ha_auth.json")), \
            patch("ha.HA_TOKEN", ""):
        yield server
    ha._forget_access_token()


class TestRadiatorParsing:
    def test_keeps_only_thermostats_sorted_by_name(self):
        states = [
            climate_state("climate.salon", name="Salon"),
            {"entity_id": "sensor.salon_battery", "state": "87", "attributes": {}},
            climate_state("climate.chambre", name="Chambre"),
        ]
        radiators = ha.parse_radiators(states)
        assert [r.name for r in radiators] == ["Chambre", "Salon"]

    def test_fields(self):
        r = ha.parse_radiators([climate_state(action="heating")])[0]
        assert r.entity_id == "climate.salon"
        assert (r.mode, r.current_temp, r.target_temp) == ("heat", 19.5, 20.0)
        assert (r.min_temp, r.max_temp, r.step) == (4.0, 35.0, 0.5)
        assert r.modes == ["heat", "auto", "off"]
        assert r.available and r.heating

    def test_unavailable_valve(self):
        state = climate_state(state="unavailable", current=None, target=None)
        r = ha.parse_radiators([state])[0]
        assert not r.available
        assert r.mode == "" and r.target_temp is None

    def test_thermostat_suffix_is_dropped_from_the_name(self):
        states = [climate_state(name="Salon Thermostat"),
                  climate_state("climate.t", name="Thermostat")]
        assert sorted(r.name for r in ha.parse_radiators(states)) == [
            "Salon", "Thermostat"]

    def test_missing_attributes_fall_back(self):
        r = ha.parse_radiators([{"entity_id": "climate.bureau", "state": "heat"}])[0]
        assert r.name == "bureau"
        assert (r.min_temp, r.max_temp, r.step) == (5.0, 30.0, 0.5)


class TestHomeAssistantSignIn:
    def test_signs_in_without_password_and_keeps_refresh_token(self, fake_ha):
        radiators = ha.fetch_radiators()
        assert [r.name for r in radiators] == ["Salon"]
        with open(ha.AUTH_PATH) as f:
            assert json.load(f)["refresh_token"] == "refresh-1"
        if os.name == "posix":
            assert os.stat(ha.AUTH_PATH).st_mode & 0o777 == 0o600

    def test_access_token_is_reused(self, fake_ha):
        ha.fetch_radiators()
        ha.fetch_radiators()
        assert fake_ha.count("/auth/login_flow") == 1
        assert fake_ha.count("/auth/token") == 1

    def test_picks_a_user_when_asked(self, fake_ha):
        fake_ha.users = ["owner", "guest"]
        assert ha.fetch_radiators()
        assert fake_ha.count("/auth/login_flow/flow-1") == 1

    def test_no_account_yet_means_onboarding(self, fake_ha):
        fake_ha.users = []
        with pytest.raises(ha.HAError) as err:
            ha.fetch_radiators()
        assert err.value.status == ha.ONBOARDING

    def test_provider_not_enabled(self, fake_ha):
        fake_ha.provider = False
        with pytest.raises(ha.HAError) as err:
            ha.fetch_radiators()
        assert err.value.status == ha.AUTH

    def test_restart_uses_stored_refresh_token(self, fake_ha):
        ha.fetch_radiators()
        ha._forget_access_token()  # what a new process starts with
        ha.fetch_radiators()
        assert fake_ha.count("/auth/login_flow") == 1  # no second sign-in

    def test_rejected_refresh_token_signs_in_again(self, fake_ha):
        ha.fetch_radiators()
        ha._forget_access_token()
        fake_ha.refresh_tokens.clear()  # e.g. Home Assistant reinstalled
        assert ha.fetch_radiators()
        assert fake_ha.count("/auth/login_flow") == 2

    def test_refused_access_token_is_renewed_once(self, fake_ha):
        ha.fetch_radiators()
        fake_ha.access_tokens.clear()
        assert ha.fetch_radiators()

    def test_refresh_token_of_another_instance_is_ignored(self, fake_ha):
        with open(ha.AUTH_PATH, "w") as f:
            json.dump({"url": "http://elsewhere:8123", "refresh_token": "x"}, f)
        ha.fetch_radiators()
        assert fake_ha.count("/auth/login_flow") == 1

    def test_long_lived_token_skips_sign_in(self, fake_ha):
        fake_ha.access_tokens.add("long-lived")
        with patch("ha.HA_TOKEN", "long-lived"):
            assert ha.fetch_radiators()
        assert fake_ha.count("/auth/login_flow") == 0

    def test_unreachable(self):
        ha._forget_access_token()
        with patch("ha.HA_TOKEN", "token"), pytest.raises(ha.HAError) as err:
            ha.fetch_radiators()  # network is disabled by the autouse fixture
        assert err.value.status == ha.UNREACHABLE


class TestRadiatorCard:
    def _signals(self, card):
        temps, modes = [], []
        card.temperature_requested.connect(lambda e, t: temps.append((e, t)))
        card.mode_requested.connect(lambda e, m, t: modes.append((e, m, t)))
        return temps, modes

    def test_shows_state(self):
        card = RadiatorCard(make_radiator(heating=True))
        assert card.name_label.text() == "Salon"
        assert card.target_label.text() == "20,0°"
        assert "19,5 °C" in card.info_label.text()
        assert "chauffe" in card.info_label.text()
        assert card.mode_btn.text() == "Manuel"

    def test_taps_are_sent_as_one_command(self):
        card = RadiatorCard(make_radiator())
        temps, _ = self._signals(card)
        card.plus_btn.click()
        card.plus_btn.click()
        card.plus_btn.click()
        assert card.target_label.text() == "21,5°"  # display follows at once
        assert temps == [] and card._temp_timer.isActive()
        card._temp_timer.timeout.emit()
        assert temps == [("climate.salon", 21.5)]

    def test_back_to_the_current_value_sends_nothing(self):
        card = RadiatorCard(make_radiator())
        temps, _ = self._signals(card)
        card.plus_btn.click()
        card.minus_btn.click()
        card._temp_timer.timeout.emit()
        assert temps == []

    def test_stays_within_range(self):
        card = RadiatorCard(make_radiator(target_temp=34.5))
        card.plus_btn.click()
        assert card.target_label.text() == "35,0°"
        assert not card.plus_btn.isEnabled()
        card.plus_btn.click()
        assert card._target == 35.0

    def test_lands_on_a_multiple_of_the_step(self):
        card = RadiatorCard(make_radiator(target_temp=19.3))
        card.plus_btn.click()
        assert card._target == 20.0

    def test_refresh_does_not_undo_a_pending_change(self):
        card = RadiatorCard(make_radiator())
        card.plus_btn.click()
        # The valve hasn't picked the command up yet: still 20.0 there.
        card.update_from(make_radiator(target_temp=20.0))
        assert card.target_label.text() == "20,5°"
        # Once it reports the new value, the hold is over...
        card.update_from(make_radiator(target_temp=20.5))
        assert card._hold_until == 0.0
        # ...and a change made elsewhere (phone, schedule) shows up.
        card.update_from(make_radiator(target_temp=17.0))
        assert card.target_label.text() == "17,0°"

    def test_hold_expires(self):
        card = RadiatorCard(make_radiator())
        card.plus_btn.click()
        card._hold_until = time.monotonic() - 1
        card.update_from(make_radiator(target_temp=20.0))
        assert card.target_label.text() == "20,0°"

    def test_mode_cycles_through_what_the_valve_supports(self):
        card = RadiatorCard(make_radiator())
        _, modes = self._signals(card)
        card.mode_btn.click()
        assert card.mode_btn.text() == "Programme"
        card.mode_btn.click()
        assert card.mode_btn.text() == "Arrêt"
        card._mode_timer.timeout.emit()
        assert modes == [("climate.salon", "off", None)]

    def test_switching_back_on_restores_the_last_target(self):
        # A valve switched off reports no target and comes back at its
        # minimum: the card must offer (and send) the previous target.
        card = RadiatorCard(make_radiator(modes=["heat", "off"], target_temp=19.0))
        _, modes = self._signals(card)
        card.mode_btn.click()  # heat -> off
        card._mode_timer.timeout.emit()
        card.update_from(make_radiator(modes=["heat", "off"], mode="off",
                                       target_temp=None))
        assert card.target_label.text() == "—"
        card.mode_btn.click()  # off -> heat
        assert card.target_label.text() == "19,0°"
        assert card.plus_btn.isEnabled()
        card._mode_timer.timeout.emit()
        assert modes[-1] == ("climate.salon", "heat", 19.0)

    def test_switching_on_a_valve_without_history_uses_a_default(self):
        card = RadiatorCard(make_radiator(modes=["heat", "off"], mode="off",
                                          target_temp=None))
        _, modes = self._signals(card)
        card.mode_btn.click()
        assert card.target_label.text() == "19,0°"
        card._mode_timer.timeout.emit()
        assert modes == [("climate.salon", "heat", 19.0)]

    def test_valve_reporting_its_minimum_does_not_replace_the_target(self):
        card = RadiatorCard(make_radiator(modes=["heat", "off"], mode="off",
                                          target_temp=None))
        card.mode_btn.click()
        # Home Assistant answers before the target was applied: 4 °C.
        card.update_from(make_radiator(modes=["heat", "off"], mode="heat",
                                       target_temp=4.0))
        assert card.target_label.text() == "19,0°"

    def test_full_mode_cycle_sends_nothing(self):
        card = RadiatorCard(make_radiator())
        _, modes = self._signals(card)
        for _ in range(3):
            card.mode_btn.click()
        card._mode_timer.timeout.emit()
        assert modes == []

    def test_unsupported_modes_are_skipped(self):
        card = RadiatorCard(make_radiator(modes=["heat", "off", "cool"]))
        card.mode_btn.click()
        assert card.mode_btn.text() == "Arrêt"
        card.mode_btn.click()
        assert card.mode_btn.text() == "Manuel"

    def test_off_hides_target_and_disables_buttons(self):
        card = RadiatorCard(make_radiator(mode="off"))
        assert card.target_label.text() == "—"
        assert not card.plus_btn.isEnabled() and not card.minus_btn.isEnabled()
        assert card.mode_btn.isEnabled()  # the way back on

    def test_unreachable_valve_is_not_adjustable(self):
        card = RadiatorCard(make_radiator(available=False, mode="",
                                          target_temp=None, current_temp=None))
        assert card.info_label.text() == "Injoignable"
        assert not card.plus_btn.isEnabled()
        assert not card.mode_btn.isEnabled()


class TestHeatingScreen:
    def test_radiators_replace_the_message(self):
        screen = HeatingScreen()
        screen.show_loading()
        assert screen.message_label.text() == "Chargement..."
        screen.show_radiators([make_radiator()])
        assert list(screen.cards) == ["climate.salon"]
        assert screen.message_label.isHidden() and not screen.scroll.isHidden()
        assert "Mis à jour" in screen.status_label.text()

    def test_refresh_updates_cards_in_place(self):
        screen = HeatingScreen()
        screen.show_radiators([make_radiator()])
        card = screen.cards["climate.salon"]
        screen.show_radiators([make_radiator(target_temp=22.0)])
        assert screen.cards["climate.salon"] is card
        assert card.target_label.text() == "22,0°"

    def test_new_radiator_rebuilds_the_list(self):
        screen = HeatingScreen()
        screen.show_radiators([make_radiator()])
        screen.show_radiators([
            make_radiator(entity_id="climate.chambre", name="Chambre"),
            make_radiator()])
        assert list(screen.cards) == ["climate.chambre", "climate.salon"]

    def test_card_requests_are_relayed(self):
        screen = HeatingScreen()
        got = []
        screen.temperature_requested.connect(lambda e, t: got.append((e, t)))
        screen.show_radiators([make_radiator()])
        card = screen.cards["climate.salon"]
        card.minus_btn.click()
        card._temp_timer.timeout.emit()
        assert got == [("climate.salon", 19.5)]

    def test_account_not_created_yet(self):
        screen = HeatingScreen()
        with patch("ha.setup_url", return_value="http://192.168.1.20:8123"):
            screen.show_error(ha.ONBOARDING)
        assert "Créez votre compte" in screen.message_label.text()
        assert "http://192.168.1.20:8123" in screen.message_label.text()

    def test_no_radiator_paired_yet(self):
        screen = HeatingScreen()
        with patch("ha.setup_url", return_value="http://192.168.1.20:8123"):
            screen.show_radiators([])
        assert "Aucun radiateur" in screen.message_label.text()
        assert "http://192.168.1.20:8123" in screen.message_label.text()

    def test_not_answering_yet(self):
        screen = HeatingScreen()
        screen.show_error(ha.UNREACHABLE)
        assert "ne répond pas encore" in screen.message_label.text()

    def test_hiccup_keeps_radiators_on_screen(self):
        screen = HeatingScreen()
        screen.show_radiators([make_radiator()])
        screen.show_error(ha.UNREACHABLE)
        assert list(screen.cards) == ["climate.salon"]
        assert screen.status_label.text() == "Home Assistant ne répond pas"

    def test_failed_command_is_flagged_and_truth_restored(self):
        screen = HeatingScreen()
        screen.show_radiators([make_radiator()])
        card = screen.cards["climate.salon"]
        card.plus_btn.click()
        screen.on_command_result("climate.salon", False)
        assert "non transmise" in screen.status_label.text()
        screen.show_radiators([make_radiator(target_temp=20.0)])
        assert card.target_label.text() == "20,0°"


class TestRoomCard:
    def _screen(self, *targets, **kwargs):
        screen = HeatingScreen()
        screen.show()
        radiators = [make_radiator(entity_id=f"climate.s{i}", name=f"Studio {i}",
                                   room="Studio", target_temp=t, **kwargs)
                     for i, t in enumerate(targets)]
        radiators.append(make_radiator(room="Salon"))
        screen.show_radiators(radiators)
        sent = []
        screen.temperature_requested.connect(lambda e, t: sent.append((e, t)))
        screen.mode_requested.connect(lambda e, m, t: sent.append((e, m, t)))
        return screen, screen.room_cards["Studio"], sent

    @staticmethod
    def _flush(screen):
        for card in screen.cards.values():
            for timer in (card._temp_timer, card._mode_timer):
                if timer.isActive():
                    timer.stop()
                    timer.timeout.emit()

    def test_step_applies_to_every_radiator_of_the_room_only(self):
        screen, room, sent = self._screen(18.0, 18.0)
        room.plus_btn.click()
        assert room.target_label.text() == "18,5°"
        self._flush(screen)
        assert sent == [("climate.s0", 18.5), ("climate.s1", 18.5)]

    @pytest.mark.parametrize("button, expected", [("plus_btn", 18.5),
                                                  ("minus_btn", 14.0)])
    def test_different_targets_are_brought_together(self, button, expected):
        screen, room, _ = self._screen(18.5, 14.0)
        assert room.target_label.text() == "14–18,5°"
        getattr(room, button).click()
        assert [screen.cards[f"climate.s{i}"].target for i in (0, 1)] == [expected] * 2

    def test_radiator_change_shows_on_the_room(self):
        screen, room, _ = self._screen(18.0, 18.0)
        room.open_btn.click()
        screen.cards["climate.s0"].plus_btn.click()
        screen._on_back()
        assert room.target_label.text() == "18–18,5°"

    def test_pending_change_survives_a_refresh(self):
        screen, room, _ = self._screen(18.0, 18.0)
        room.plus_btn.click()
        screen.show_radiators([c.radiator for c in screen.cards.values()])
        assert room.target_label.text() == "18,5°"

    def test_mode_off_and_back_restores_each_target(self):
        screen, room, sent = self._screen(18.0, 16.0, modes=["heat", "off"])
        room.mode_btn.click()
        assert room.mode_btn.text() == "Arrêt"
        assert room.target_label.text() == "—" and not room.plus_btn.isEnabled()
        room.mode_btn.click()
        assert room.target_label.text() == "16–18°"
        sent.clear()
        room.mode_btn.click()
        self._flush(screen)
        assert [s[:2] for s in sent] == [("climate.s0", "off"), ("climate.s1", "off")]

    def test_mixed_modes_switch_everything_on(self):
        screen = HeatingScreen()
        screen.show_radiators([
            make_radiator(entity_id="climate.a", room="Studio"),
            make_radiator(entity_id="climate.b", room="Studio", mode="off",
                          target_temp=None),
            make_radiator(room="Salon")])
        room = screen.room_cards["Studio"]
        assert room.mode_btn.text() == "Mixte"
        room.mode_btn.click()
        assert room.mode_btn.text() == "Manuel"

    def test_unreachable_radiator_is_left_alone(self):
        screen = HeatingScreen()
        screen.show_radiators([
            make_radiator(entity_id="climate.a", room="Studio", available=False,
                          mode=""),
            make_radiator(room="Salon")])
        room = screen.room_cards["Studio"]
        assert not room.mode_btn.isEnabled() and not room.plus_btn.isEnabled()
        assert room.target_label.text() == "—"


class TestHeatingRooms:
    def _radiators(self):
        return [
            make_radiator(entity_id="climate.a", name="Entrée", room="Entrée"),
            make_radiator(entity_id="climate.b", name="Salon 1", room="Salon",
                          heating=True),
            make_radiator(entity_id="climate.c", name="Salon 2", room="Salon",
                          available=False, mode="", current_temp=None),
            make_radiator(entity_id="climate.d", name="Sans pièce"),
        ]

    def test_rooms_come_from_home_assistant(self, fake_ha):
        fake_ha.rooms = {"climate.salon": "Séjour"}
        assert ha.fetch_radiators()[0].room == "Séjour"

    def test_failed_room_lookup_keeps_the_last_rooms(self, fake_ha):
        fake_ha.rooms = {"climate.salon": "Séjour"}
        ha.fetch_radiators()
        fake_ha.rooms = None
        assert ha.fetch_radiators()[0].room == "Séjour"

    def test_groups_sorted_with_unplaced_devices_last(self):
        groups = group_by_room(self._radiators())
        assert [room for room, _ in groups] == ["Entrée", "Salon", "Autres"]

    def test_room_summary(self):
        salon = group_by_room(self._radiators())[1][1]
        assert room_summary(salon) == "19,5 °C  ·  2 radiateurs  ·  chauffe  ·  1 injoignable"

    def test_navigation_room_then_back(self):
        screen = HeatingScreen()
        screen.show()
        left = []
        screen.back_to_home.connect(lambda: left.append(True))
        screen.show_radiators(self._radiators())
        assert screen.rooms_scroll.isVisible() and not screen.scroll.isVisible()

        screen.room_cards["Salon"].open_btn.click()
        assert screen.scroll.isVisible() and screen.title_label.text() == "Salon"
        assert screen.cards["climate.b"].isVisible()
        assert not screen.cards["climate.a"].isVisible()

        screen._on_back()
        assert screen.rooms_scroll.isVisible() and not left
        screen._on_back()
        assert left

    def test_refresh_stays_in_the_room(self):
        screen = HeatingScreen()
        screen.show()
        screen.show_radiators(self._radiators())
        screen.room_cards["Salon"].open_btn.click()
        card = screen.cards["climate.b"]
        screen.show_radiators(self._radiators())
        assert screen.cards["climate.b"] is card
        assert screen.title_label.text() == "Salon" and screen.scroll.isVisible()

    def test_single_room_opens_directly(self):
        screen = HeatingScreen()
        screen.show()
        left = []
        screen.back_to_home.connect(lambda: left.append(True))
        screen.show_radiators([make_radiator(room="Salon")])
        assert screen.scroll.isVisible() and not screen.rooms_scroll.isVisible()
        screen._on_back()
        assert left


class TestHeatingCommands:
    def test_command_sends_mode_then_temperature(self, fake_ha):
        ha.send_command("climate.salon", "heat", 21.5)
        assert fake_ha.services == [
            ("/api/services/climate/set_hvac_mode",
             {"entity_id": "climate.salon", "hvac_mode": "heat"}),
            ("/api/services/climate/set_temperature",
             {"entity_id": "climate.salon", "temperature": 21.5}),
        ]

    def test_command_failure_is_reported(self):
        ha._forget_access_token()
        with patch("ha.HA_TOKEN", "token"), pytest.raises(ha.HAError):
            ha.send_command("climate.salon", None, 21.0)

    def test_switching_off_cancels_a_pending_target(self):
        card = RadiatorCard(make_radiator())
        sent = []
        card.temperature_requested.connect(lambda *a: sent.append(a))
        card._step(1)
        card.set_mode("off")
        card._send_temperature()
        assert sent == []
