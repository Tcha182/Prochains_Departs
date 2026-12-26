"""Builders and stand-ins shared by the tests."""

import time
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import requests
from PyQt5.QtWidgets import QLabel, QPushButton

import tasks
from models import Departure, Favourite, Radiator


class ManualRunner:
    """Stands in for tasks.TaskRunner: work waits until the test runs it."""

    def __init__(self, parent=None):
        self.pending = []  # [(work, on_done)]
        self.closed = False

    def run(self, work, on_done):
        self.pending.append((work, on_done))

    def finish(self, index=0):
        """Do one pending piece of work, and deliver its outcome."""
        work, on_done = self.pending.pop(index)
        on_done(*tasks.call(work))

    def finish_all(self):
        while self.pending:
            self.finish()

    def shutdown(self):
        self.closed = True


def make_favourite(n=1, **kwargs):
    fields = dict(stop_area_id=str(n), stop_name=f"Stop {n}", line_id=f"L{n}",
                  line_name=str(n), direction="Aller", destination_name=f"Terminus {n}")
    return Favourite(**{**fields, **kwargs})


def make_departure(minutes=5.0, **kwargs):
    fields = dict(
        line_name="259", destination="Terminus 1",
        expected_iso=(datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat(),
        departure_status="onTime", direction_ref="Aller",
        fetched_at=time.monotonic(), eta_seconds=minutes * 60)
    return Departure(**{**fields, **kwargs})


def make_siri_response(departures, timestamp=None):
    """A stop-monitoring answer. Each departure is a dict; `minutes` from the
    server's time, None for no announced time."""
    now = datetime.now(timezone.utc)
    visits = []
    for d in departures:
        minutes = d.get("minutes", 5)
        visits.append({"MonitoredVehicleJourney": {
            "PublishedLineName": [{"value": d.get("line_name", "259")}],
            "DestinationName": [{"value": d.get("destination", "Terminus 1")}],
            "LineRef": {"value": "STIF:Line::C02000:"},
            "DirectionRef": {"value": d.get("direction_ref", "Aller")},
            "MonitoredCall": {
                "ExpectedDepartureTime": None if minutes is None else
                    (now + timedelta(minutes=minutes)).isoformat(),
                "DepartureStatus": d.get("status", "onTime"),
                "VehicleAtStop": d.get("vehicle_at_stop", False),
            }}})
    return {"Siri": {"ServiceDelivery": {
        "ResponseTimestamp": timestamp or now.isoformat(),
        "StopMonitoringDelivery": [{"MonitoredStopVisit": visits}]}}}


def json_response(payload=None, status=200):
    """What requests.get returns."""
    resp = MagicMock(status_code=status)
    resp.json.return_value = payload
    if status >= 400:
        resp.raise_for_status.side_effect = requests.HTTPError(
            f"HTTP {status}", response=resp)
    return resp


def make_radiator(**kwargs):
    fields = dict(entity_id="climate.salon", name="Salon", mode="heat",
                  modes=["heat", "auto", "off"], current_temp=19.5,
                  target_temp=20.0, min_temp=4.0, max_temp=35.0, step=0.5)
    return Radiator(**{**fields, **kwargs})


def texts(widget):
    """Texts of the labels showing in a widget (which may itself be hidden)."""
    return [label.text() for label in widget.findChildren(QLabel)
            if label.isVisibleTo(widget) and label.text()]


def button(widget, text):
    return next(b for b in widget.findChildren(QPushButton)
                if b.isVisibleTo(widget) and text in b.text())
