"""Home screen: rows, groups, edit mode, undo."""

import time
from datetime import datetime
from unittest.mock import patch

import pytest

from helpers import make_departure, make_favourite, texts
from models import Departure
from widgets import DepartureRow, FavouriteGroup, HomeScreen


def make_row(departure, destination="Terminus 1"):
    row = DepartureRow()
    row.show_departure(departure, destination)
    return row


class TestDepartureRow:
    @pytest.mark.parametrize("minutes, text, state", [
        (8, "8 min", ""), (0.5, "< 1 min", "imminent"), (-0.75, "Parti", "gone")])
    def test_countdown(self, minutes, text, state):
        fetched_at = time.monotonic() - 600
        row = make_row(make_departure(minutes + 10, fetched_at=fetched_at))
        assert row.countdown_label.text() == text
        assert (row.countdown_label.property("state") or "") == state
        assert not row.isHidden()

    def test_counts_down_then_goes(self):
        row = make_row(make_departure(2))
        shown = []
        for later in (0, 65, 125, 160, 185):
            with patch("time.monotonic", return_value=time.monotonic() + later):
                row.update_countdown()
            shown.append((row.countdown_label.text(), row.isHidden()))
        assert shown == [("2 min", False), ("< 1 min", False), ("< 1 min", False),
                         ("Parti", False), ("Parti", True)]

    def test_clock_jump_changes_nothing(self):
        """The Pi has no RTC: NTP can move its clock by hours."""
        row = make_row(make_departure(8))
        with patch("time.time", return_value=time.time() + 3600):
            row.update_countdown()
        assert row.countdown_label.text() == "8 min" and not row.isHidden()

    def test_no_announced_time(self):
        row = make_row(Departure("1", "X", ""))
        assert row.countdown_label.text() == "--"
        assert row.clock_label.text() == ""
        assert not row.isHidden()

    @pytest.mark.parametrize("fields, text", [
        ({}, "À l'heure"), ({"departure_status": "delayed"}, "En retard"),
        ({"vehicle_at_stop": True}, "À l'arrêt"), ({"departure_status": "noReport"}, "")])
    def test_status(self, fields, text):
        assert make_row(make_departure(**fields)).status_label.text() == text

    def test_cancelled(self):
        row = make_row(make_departure(5, departure_status="cancelled"))
        assert row.countdown_label.text() == "Annulé"
        assert row.dest_label.font().strikeOut()
        assert not row.isHidden()
        row = make_row(make_departure(-2, departure_status="cancelled"))
        assert row.isHidden()

    def test_clock_time(self):
        row = make_row(make_departure(expected_iso="2026-06-01T10:30:00Z"))
        expected = datetime.fromisoformat("2026-06-01T10:30:00+00:00").astimezone()
        assert row.clock_label.text() == expected.strftime("%H:%M")

    def test_destination_only_when_it_adds_something(self):
        assert make_row(make_departure(destination="terminus-1")).dest_label.isHidden()
        assert not make_row(make_departure(destination="Ailleurs")).dest_label.isHidden()


class TestFavouriteGroup:
    def test_header(self):
        group = FavouriteGroup(make_favourite(1, line_color="3C91DC"))
        assert group.header_label.text() == "Stop 1  →  Terminus 1"
        assert "#3C91DC" in group.badge.styleSheet()
        whole = make_favourite(1, destination_name="", direction_label="A, B")
        assert FavouriteGroup(whole).header_label.text() == "Stop 1  →  A, B"
        bare = make_favourite(1, destination_name="")
        assert FavouriteGroup(bare).header_label.text() == "Stop 1"

    def test_odd_line_colours(self):
        FavouriteGroup(make_favourite(1, line_color=""))
        FavouriteGroup(make_favourite(1, line_color=None))

    def test_messages(self):
        group = FavouriteGroup(make_favourite())
        group.show_departures(None)
        assert "En attente des horaires..." in texts(group)
        group.show_departures([])
        assert "Aucun départ prévu" in texts(group)
        group.show_departures([make_departure()])
        assert group.message_label.isHidden()

    def test_says_so_once_every_train_has_left(self):
        group = FavouriteGroup(make_favourite())
        group.show_departures([make_departure(1)])
        with patch("time.monotonic", return_value=time.monotonic() + 600):
            group.update_countdowns()
        assert "Aucun départ prévu" in texts(group)

    def test_rows_are_reused(self):
        group = FavouriteGroup(make_favourite())
        group.show_departures([make_departure(m) for m in (1, 2, 3)])
        rows = list(group.rows)
        group.show_departures([make_departure(9)])
        assert group.rows == rows
        assert [r.isHidden() for r in rows] == [False, True, True]
        group.update_countdowns()
        assert rows[1].isHidden()

    def test_stale_and_traffic(self):
        group = FavouriteGroup(make_favourite())
        group.show_departures([make_departure()], stale=True, traffic=["Panne", "Colis"])
        assert not group.stale_label.isHidden()
        assert group.traffic_label.text().count("⚠") == 2
        group.show_departures([make_departure()])
        assert group.stale_label.isHidden() and group.traffic_label.isHidden()
        # Nothing to call stale when nothing was ever fetched
        group.show_departures(None, stale=True)
        assert group.stale_label.isHidden()


class TestHomeScreen:
    def test_empty_state(self):
        home = HomeScreen()
        home.show_favourites([], {})
        assert not home.empty_label.isHidden() and home.scroll.isHidden()
        home.show_favourites([make_favourite()], {})
        assert home.empty_label.isHidden() and not home.scroll.isHidden()
        home.show_favourites([], {})
        assert not home.empty_label.isHidden() and home.groups == []

    def test_groups_are_kept_moved_and_removed(self):
        home = HomeScreen()
        a, b, c = (make_favourite(n) for n in (1, 2, 3))
        home.show_favourites([a, b], {})
        group_a, group_b = home.groups
        home.show_favourites([b, c, a], {})
        assert home.groups[0] is group_b and home.groups[2] is group_a
        layout = home.scroll_layout
        assert [layout.itemAt(i).widget() for i in range(3)] == home.groups
        home.show_favourites([c], {})
        assert group_a.isHidden() and len(home.groups) == 1
        assert layout.itemAt(0).widget() is home.groups[0]

    def test_edit_mode(self):
        home = HomeScreen()
        home.show_favourites([make_favourite(1), make_favourite(2)], {})
        first, last = home.groups
        assert first.delete_btn.isHidden()
        home.edit_btn.click()
        assert home.edit_mode and not first.delete_btn.isHidden()
        assert not first.up_btn.isEnabled() and first.down_btn.isEnabled()
        assert last.up_btn.isEnabled() and not last.down_btn.isEnabled()
        for btn in (first.up_btn, first.down_btn, first.delete_btn):
            assert min(btn.width(), btn.height()) >= 44
        home.edit_btn.click()
        assert first.delete_btn.isHidden()

    def test_signals(self):
        home = HomeScreen()
        got = []
        home.add_requested.connect(lambda: got.append("add"))
        home.refresh_requested.connect(lambda: got.append("refresh"))
        home.delete_requested.connect(lambda fav: got.append(("delete", fav.stop_name)))
        home.move_requested.connect(lambda fav, d: got.append((fav.stop_name, d)))
        home.show_favourites([make_favourite(1), make_favourite(2)], {})
        home.add_btn.click()
        home.refresh_btn.click()
        home.groups[0].delete_btn.click()
        home.groups[0].down_btn.click()
        assert got == ["add", "refresh", ("delete", "Stop 1"), ("Stop 1", 1)]

    def test_header_clock_in_french(self):
        home = HomeScreen()
        home.update_clock(datetime(2026, 9, 26, 7, 5))
        assert home.header_clock.text() == "07:05"
        assert home.header_date.text() == "samedi 26 septembre"
        home.update_clock(datetime(2026, 12, 1, 8, 0))
        assert home.header_date.text() == "mardi 1er décembre"

    def test_status(self):
        home = HomeScreen()
        home.set_status("Panne", error=True)
        assert home.updated_label.property("state") == "error"
        home.set_status("OK")
        assert home.updated_label.property("state") == ""
