"""IDFM client: departures, traffic info, line and stop search."""

import logging
import time
from unittest.mock import patch

import pytest
import requests

import idfm
from helpers import json_response, make_favourite, make_siri_response


class TestParseDepartures:
    def test_fields(self):
        data = make_siri_response([{
            "destination": "Saint-Germain-En-Laye <RER>", "minutes": 10,
            "direction_ref": "Retour", "vehicle_at_stop": True}])
        [d] = idfm.parse_departures(data)
        assert (d.line_name, d.destination) == ("259", "Saint-Germain-En-Laye <RER>")
        assert (d.departure_status, d.direction_ref) == ("onTime", "Retour")
        assert d.vehicle_at_stop
        assert d.eta_seconds == pytest.approx(600, abs=1)
        assert d.fetched_at == pytest.approx(time.monotonic(), abs=5)

    @pytest.mark.parametrize("data", [
        {}, {"Siri": {"ServiceDelivery": {"StopMonitoringDelivery": []}}},
        {"Siri": {"ServiceDelivery": {"StopMonitoringDelivery": [{}]}}}])
    def test_empty_responses(self, data):
        assert idfm.parse_departures(data) == []

    def test_wait_is_counted_from_the_server_clock(self):
        """The Pi has no RTC: its clock may be off by hours."""
        with patch("time.time", return_value=0):
            [d] = idfm.parse_departures(make_siri_response([{"minutes": 5}]))
        assert d.eta_seconds == pytest.approx(300, abs=1)

    def test_local_clock_without_server_time(self):
        data = make_siri_response([{"minutes": 5}], timestamp="?")
        assert idfm.parse_departures(data)[0].eta_seconds == pytest.approx(300, abs=2)


class TestFetchDepartures:
    def _fetch(self, http_get, favourites, departures):
        http_get.return_value = json_response(make_siri_response(departures))
        update = idfm.fetch_departures(favourites)
        assert not update.error and update.server_answered
        return [update.departures[f.key] for f in favourites]

    def test_no_favourites(self, http_get):
        assert idfm.fetch_departures([]).departures == {}
        http_get.assert_not_called()

    def test_favourites_of_one_stop_and_line_share_a_request(self, http_get):
        """Two branches with one DirectionRef must stay separate."""
        north = make_favourite(1, destination_name="Robinson")
        south = make_favourite(1, destination_name="Saint-Rémy")
        a, b = self._fetch(http_get, [north, south], [
            {"destination": "Robinson"}, {"destination": "Saint-Rémy"}])
        assert [d.destination for d in a] == ["Robinson"]
        assert [d.destination for d in b] == ["Saint-Rémy"]
        assert http_get.call_count == 1

    def test_direction_filter(self, http_get):
        way = make_favourite(1, direction="Aller", destination_name="")
        both = make_favourite(1, direction="", destination_name="")
        a, b = self._fetch(http_get, [way, both], [
            {"destination": "X", "direction_ref": "Aller"},
            {"destination": "Y", "direction_ref": "Retour"}])
        assert [d.destination for d in a] == ["X"]
        assert [d.destination for d in b] == ["X", "Y"]

    def test_soonest_first_untimed_last_five_at_most(self, http_get):
        fav = make_favourite()
        [deps] = self._fetch(http_get, [fav], [
            {"minutes": m} for m in (None, 30, 5, 20)])
        assert [round(d.eta_seconds / 60) for d in deps] == [5, 20, 30, 0]
        [deps] = self._fetch(http_get, [fav], [{"minutes": m} for m in range(1, 9)])
        assert len(deps) == 5

    def test_arrivals_at_the_terminus_are_left_out(self, http_get):
        fav = make_favourite(1, stop_name="Gare de Lyon", destination_name="", direction="")
        [deps] = self._fetch(http_get, [fav], [
            {"destination": "Paris Gare de Lyon"}, {"destination": "Melun"}])
        assert [d.destination for d in deps] == ["Melun"]

    def test_similar_name_is_not_the_terminus(self, http_get):
        fav = make_favourite(1, stop_name="Mairie", destination_name="", direction="")
        [deps] = self._fetch(http_get, [fav], [{"destination": "Mairie de Montreuil"}])
        assert len(deps) == 1

    def test_one_bad_stop_does_not_cost_the_others(self):
        good, bad, down = make_favourite(1), make_favourite(2), make_favourite(3)
        broken = make_siri_response([])
        broken["Siri"]["ServiceDelivery"]["StopMonitoringDelivery"][0][
            "MonitoredStopVisit"] = ["not a visit"]

        def answer(url, params=None, **_):
            stop = params["MonitoringRef"].split(":")[3]
            if stop == "3":
                raise requests.ConnectionError("down")
            return json_response(broken if stop == "2" else make_siri_response([{}]))

        with patch("requests.get", side_effect=answer):
            update = idfm.fetch_departures([good, bad, down])
        assert list(update.departures) == [good.key]
        assert len(update.departures[good.key]) == 1
        assert update.error and update.server_answered

    @pytest.mark.parametrize("failure, message, answered", [
        (json_response(status=401), "Clé API invalide - voir Paramètres", True),
        (json_response(status=429), "Erreur serveur: quota API dépassé", True),
        (json_response(status=503), "Erreur serveur (503)", True),
        (requests.ConnectTimeout("x" * 200), "Erreur réseau: délai dépassé", False),
        (requests.ConnectionError("x" * 200), "Pas de connexion réseau", False),
    ])
    def test_errors(self, http_get, failure, message, answered):
        http_get.side_effect = [failure]
        update = idfm.fetch_departures([make_favourite()])
        assert (update.departures, update.error, update.server_answered) == (
            {}, message, answered)


def general_message(infos):
    return {"Siri": {"ServiceDelivery": {
        "ResponseTimestamp": "2026-10-25T08:00:00Z",
        "GeneralMessageDelivery": [{"InfoMessage": infos}]}}}


def info(text, channel="Perturbation", until="2026-10-25T20:00:00Z",
         msg_type="SHORT_MESSAGE"):
    return {"InfoChannelRef": {"value": channel}, "ValidUntilTime": until,
            "Content": {"Message": [{"MessageType": msg_type,
                                     "MessageText": {"value": text}}]}}


class TestTraffic:
    def test_keeps_current_perturbations_only(self):
        assert idfm.parse_traffic(general_message([
            info("Trafic interrompu entre A et B"),
            info("Nouveau: abonnement", channel="Commercial"),
            info("Travaux termines", until="2026-10-24T20:00:00Z"),
            info("Trafic interrompu entre A et B"),
        ])) == ["Trafic interrompu entre A et B"]

    def test_prefers_short_message_and_strips_html(self):
        both = info("<p>Long  <b>texte</b></p>", msg_type="LONG_MESSAGE")
        assert idfm.parse_traffic(general_message([both])) == ["Long texte"]
        both["Content"]["Message"].append(
            {"MessageType": "SHORT_MESSAGE", "MessageText": {"value": "Court"}})
        assert idfm.parse_traffic(general_message([both])) == ["Court"]

    def test_truncates_and_caps_count(self):
        messages = idfm.parse_traffic(general_message([info("x" * 500), info("b"), info("c")]))
        assert len(messages) == idfm.MAX_TRAFFIC_MESSAGES
        assert len(messages[0]) == idfm.MAX_TRAFFIC_CHARS

    @pytest.mark.parametrize("data", [
        {}, {"Siri": {"ServiceDelivery": {"GeneralMessageDelivery": [{}]}}}])
    def test_empty_or_odd_payloads(self, data):
        assert idfm.parse_traffic(data) == []

    def test_failed_line_is_left_out(self, http_get):
        http_get.side_effect = [json_response(general_message([info("Panne")])),
                                json_response(status=403)]
        assert idfm.fetch_traffic(["L1", "L2", "L1"]) == {"L1": ["Panne"]}
        assert http_get.call_count == 2  # duplicates fetched once


def records(rows, total=None):
    return json_response({"results": rows,
                          "total_count": len(rows) if total is None else total})


def wheres(http_get):
    return [c.kwargs["params"]["where"] for c in http_get.call_args_list]


class TestLineSearch:
    def test_lines(self, http_get):
        http_get.return_value = records([
            {"id_line": "C3", "shortname_line": "10", "transportmode": "bus",
             "networkname": "Mobi", "name_line": "Gare - Mairie"},
            {"id_line": "C2", "shortname_line": "2", "colourweb_hexa": None},
            {"id_line": "C1", "shortname_line": None, "name_line": "Navette"}])
        results = idfm.search_lines("x", "bus")
        assert [line.line_name for line in results.items] == ["2", "10", "Navette"]
        ten = results.items[1]
        assert (ten.network, ten.long_name) == ("Mobi", "Gare - Mairie")
        assert results.items[0].line_color == "FFFFFF"
        assert not results.truncated
        assert wheres(http_get) == ['suggest(shortname_line, "x") AND transportmode="bus"']

    def test_whole_mode_needs_no_text_filter(self, http_get):
        http_get.return_value = records([])
        idfm.search_lines("", "metro")
        assert wheres(http_get) == ['transportmode="metro"']

    def test_long_list_is_sorted_by_the_api_and_flagged(self, http_get):
        http_get.return_value = records([{"id_line": str(i)} for i in range(100)], total=1500)
        assert idfm.search_lines("", "bus").truncated
        assert http_get.call_args.kwargs["params"]["order_by"] == "shortname_line"

    def test_exactly_one_page_is_not_truncated(self, http_get):
        http_get.return_value = records([{"id_line": str(i)} for i in range(100)])
        assert not idfm.search_lines("", "bus").truncated

    def test_rejected_filter_falls_back(self, http_get):
        http_get.side_effect = [json_response(status=400), json_response(status=400),
                                records([{"id_line": "C1"}])]
        assert len(idfm.search_lines('a"\\', "bus").items) == 1
        assert [w.split(" AND ")[0] for w in wheres(http_get)] == [
            'suggest(shortname_line, "a")', 'shortname_line like "a"', '"a"']

    def test_every_filter_rejected(self, http_get):
        http_get.return_value = json_response(status=400)
        with pytest.raises(idfm.IdfmError, match="400"):
            idfm.search_lines("a", "bus")
        assert http_get.call_count == 3

    def test_other_errors_are_not_retried(self, http_get):
        http_get.return_value = json_response(status=500)
        with pytest.raises(idfm.IdfmError):
            idfm.search_lines("a", "bus")
        assert http_get.call_count == 1

    def test_lines_by_id(self, http_get):
        http_get.side_effect = lambda *a, **k: records([{"id_line": "C1"}])
        idfm.lines_by_id([])
        http_get.assert_not_called()
        idfm.lines_by_id([f"C{i}" for i in range(41)])
        first, second = wheres(http_get)
        assert first.startswith('id_line="C0" OR id_line="C1"')
        assert second == 'id_line="C40"'


class TestStopSearch:
    def test_stops_on_line(self, http_get):
        """Every page is fetched; one entry per name."""
        page = [{"stop_name": f"S{i:03}", "stop_id": f"IDFM:{i}"} for i in range(100)]
        http_get.side_effect = [records(page, 101), records(
            [{"stop_name": "S000", "stop_id": "IDFM:other"}, {"stop_name": "A"}], 102)]
        stops = idfm.stops_on_line("C1")
        assert len(stops) == 101
        assert [s.stop_name for s in stops[:2]] == ["A", "S000"]
        assert stops[1].stop_id == "IDFM:0"
        assert wheres(http_get)[0] == 'id="IDFM:C1"'

    def test_grouped_by_name_and_town(self, http_get):
        http_get.return_value = records([
            {"stop_name": "Mairie Nord", "id": "IDFM:C1", "stop_id": "a"},  # no town
            {"stop_name": "Mairie", "nom_commune": "Lyon", "id": "IDFM:C1", "stop_id": "b"},
            {"stop_name": "Mairie", "nom_commune": "Lyon", "id": "IDFM:C2", "stop_id": "c"},
            {"stop_name": "Mairie", "nom_commune": "Bondy", "id": "IDFM:C3", "stop_id": "d"},
            {"stop_name": "Grande Mairie", "nom_commune": "Ivry", "id": "IDFM:C4"}])
        results = idfm.search_stops("mairie")
        assert [(m.stop_name, m.town) for m in results.items] == [
            ("Mairie", "Bondy"), ("Mairie", "Lyon"),  # exact name first
            ("Grande Mairie", "Ivry"), ("Mairie Nord", "")]
        assert results.items[1].routes == {"C1": "b", "C2": "c"}

    def test_big_hubs_are_fetched_beyond_the_first_page(self, http_get):
        page = [{"stop_name": f"S{i}", "id": "IDFM:C1"} for i in range(100)]
        http_get.side_effect = lambda *a, **k: records(page, 900)
        assert idfm.search_stops("s").truncated
        assert [c.kwargs["params"]["offset"] for c in http_get.call_args_list] == [
            0, 100, 200, 300, 400]


class TestFindDirections:
    def test_bus_stop_is_looked_up(self, http_get):
        http_get.side_effect = [
            records([{"arrname": "Halévy", "zdaid": 50980}]),
            json_response(make_siri_response([
                {"destination": "A", "direction_ref": "1"},
                {"destination": "A", "direction_ref": "1"},
                {"destination": "B", "direction_ref": "2"}, {"destination": None}]))]
        assert idfm.find_directions("IDFM:423181", "C1") == (
            "50980", "Halévy", [("A", "1"), ("B", "2")])
        assert wheres_first(http_get) == 'arrid="423181"'

    def test_station_id_is_the_area(self, http_get):
        http_get.return_value = json_response(make_siri_response([]))
        assert idfm.find_directions("IDFM:monomodalStopPlace:43114", "C1") == ("43114", "", [])
        assert http_get.call_count == 1

    def test_unknown_stop(self, http_get):
        http_get.return_value = records([])
        with pytest.raises(idfm.IdfmError, match="introuvable"):
            idfm.find_directions("IDFM:1", "C1")


def wheres_first(http_get):
    return http_get.call_args_list[0].kwargs["params"]["where"]


@pytest.mark.live
class TestLive:
    """The real APIs. Real-time ones need API_TOKEN in .env."""

    def test_lines_and_stops(self):
        lines = idfm.search_lines("259", "bus").items
        line = next(line for line in lines if line.line_name == "259")
        assert line.network
        assert idfm.lines_by_id([line.line_id])[0].line_name == "259"
        assert idfm.stops_on_line(line.line_id)
        assert idfm.search_lines("", "bus").truncated

    def test_stop_search(self):
        results = idfm.search_stops("chatelet")
        assert any("Châtelet" in m.stop_name and m.routes for m in results.items)

    def test_departures(self):
        if not idfm.get_api_token():
            pytest.skip("no API_TOKEN")
        fav = make_favourite(1, stop_area_id="50980", line_id="C02000",
                             direction="", destination_name="")
        update = idfm.fetch_departures([fav])
        assert not update.error
        logging.info("%s", update.departures)
