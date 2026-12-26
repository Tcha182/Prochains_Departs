"""Data classes, name comparison and JSON persistence."""

import json
import os
import time
from unittest.mock import patch

import pytest

from helpers import make_departure
from models import (
    AppSettings, Favourite, is_same_place, load_favourites, load_settings,
    normalize, save_api_token, save_favourites, save_settings,
)


@pytest.fixture
def tmp_fav_path(tmp_path):
    path = str(tmp_path / "favourites.json")
    with patch("models.FAVOURITES_PATH", path):
        yield path


@pytest.fixture
def sample_favourite():
    return Favourite(
        stop_area_id="50980", stop_name="Pavillon Halevy", line_id="C02000",
        line_name="259", line_color="3C91DC", line_text_color="FFFFFF",
        direction="1", destination_name="Saint-Germain-En-Laye")


class TestPersistence:
    def test_save_and_load_roundtrip(self, tmp_fav_path, sample_favourite):
        favs = [sample_favourite]
        with patch("models.FAVOURITES_PATH", tmp_fav_path):
            save_favourites(favs)
            loaded = load_favourites()
        assert len(loaded) == 1
        assert loaded[0].stop_area_id == "50980"
        assert loaded[0].line_color == "3C91DC"
        assert loaded[0].destination_name == "Saint-Germain-En-Laye"

    def test_load_nonexistent_file(self, tmp_path):
        path = str(tmp_path / "does_not_exist.json")
        with patch("models.FAVOURITES_PATH", path):
            assert load_favourites() == []

    def test_load_corrupt_json(self, tmp_path):
        path = str(tmp_path / "bad.json")
        with open(path, "w") as f:
            f.write("NOT JSON{{{")
        with patch("models.FAVOURITES_PATH", path):
            assert load_favourites() == []

    def test_load_empty_list(self, tmp_path):
        path = str(tmp_path / "empty.json")
        with open(path, "w") as f:
            json.dump([], f)
        with patch("models.FAVOURITES_PATH", path):
            assert load_favourites() == []

    def test_save_multiple(self, tmp_fav_path):
        favs = [
            Favourite("1", "Stop A", "L1", "Bus 1"),
            Favourite("2", "Stop B", "L2", "Bus 2", line_color="FF0000"),
        ]
        with patch("models.FAVOURITES_PATH", tmp_fav_path):
            save_favourites(favs)
            loaded = load_favourites()
        assert len(loaded) == 2
        assert loaded[1].line_color == "FF0000"

    def test_corrupt_file_is_kept_aside(self, tmp_path):
        """A corrupt file must not be silently overwritten by the next save."""
        path = str(tmp_path / "favourites.json")
        with open(path, "w") as f:
            f.write("NOT JSON{{{")
        with patch("models.FAVOURITES_PATH", path):
            assert load_favourites() == []
            save_favourites([Favourite("1", "A", "L1", "1")])
        backups = [n for n in os.listdir(tmp_path) if ".corrupt-" in n]
        assert len(backups) == 1
        with open(tmp_path / backups[0]) as f:
            assert f.read() == "NOT JSON{{{"

    def test_unknown_fields_are_ignored(self, tmp_path):
        path = str(tmp_path / "favourites.json")
        with open(path, "w") as f:
            json.dump([{"stop_area_id": "1", "stop_name": "A", "line_id": "L",
                        "line_name": "1", "future_field": True}], f)
        with patch("models.FAVOURITES_PATH", path):
            loaded = load_favourites()
        assert loaded[0].stop_name == "A"

    def test_unicode_persistence(self, tmp_fav_path):
        fav = Favourite("1", "Pavillon Halévy", "L1", "259", destination_name="Saint-Germain-en-Laye <RER>")
        with patch("models.FAVOURITES_PATH", tmp_fav_path):
            save_favourites([fav])
            loaded = load_favourites()
        assert loaded[0].stop_name == "Pavillon Halévy"
        assert loaded[0].destination_name == "Saint-Germain-en-Laye <RER>"


class TestFavouriteModel:
    def test_key(self, sample_favourite):
        f = sample_favourite
        assert f.key == f"{f.stop_area_id}_{f.line_id}_{f.direction}_{f.destination_name}"

    def test_favourites_saved_before_direction_label_still_load(self, tmp_fav_path):
        with open(tmp_fav_path, "w") as f:
            json.dump([{"stop_area_id": "1", "stop_name": "A", "line_id": "L",
                        "line_name": "1", "direction": "Aller"}], f)
        assert load_favourites()[0].direction_label == ""


class TestDeparture:
    def test_remaining_ignores_the_wall_clock(self):
        departure = make_departure(minutes=5)
        with patch("time.time", return_value=time.time() + 3600):
            assert 299 < departure.remaining() <= 300


class TestSamePlace:
    @pytest.mark.parametrize("a, b", [
        ("Gare de Lyon", "Paris Gare de Lyon"),
        ("Gare de Lyon", "Gare de Lyon <RER>"),
        ("Saint-Germain-en-Laye", "SAINT GERMAIN EN LAYE (RER)"),
        ("Porte d'Orléans", "Porte d\u2019Orleans"),
    ])
    def test_same(self, a, b):
        assert is_same_place(a, b) and is_same_place(b, a)

    @pytest.mark.parametrize("a, b", [
        ("Mairie", "Mairie de Montreuil"),
        ("Gare", "Gare de Lyon"),
        ("Cité", "Cité Universitaire"),
        ("Paris", "Paris Saint-Lazare"),
        ("", ""),
        ("", "Nation"),
    ])
    def test_different(self, a, b):
        assert not is_same_place(a, b) and not is_same_place(b, a)


class TestStorageRobustness:
    @pytest.mark.parametrize("content", [
        b"\xff\xfe\x00", b"[]", b"null", b"{",
        b'{"theme": "foo", "sleep_delay_minutes": "x", "evening_brightness": null}'])
    def test_bad_settings_fall_back_to_defaults(self, tmp_path, content):
        path = tmp_path / "settings.json"
        path.write_bytes(content)
        with patch("models.SETTINGS_PATH", str(path)):
            assert load_settings() == AppSettings()

    def test_valid_settings_are_kept(self, tmp_path):
        wanted = AppSettings("light", 0, 25)
        with patch("models.SETTINGS_PATH", str(tmp_path / "settings.json")):
            save_settings(wanted)
            assert load_settings() == wanted

    def test_saving_the_token_keeps_the_rest_of_env(self, tmp_path):
        path = tmp_path / ".env"
        path.write_text("HA_URL=http://ha:8123\nAPI_TOKEN=old\nHA_TOKEN=secret\n")
        with patch("models.ENV_PATH", str(path)):
            assert save_api_token(" new\n") == "new"
        assert path.read_text().split() == [
            "API_TOKEN=new", "HA_URL=http://ha:8123", "HA_TOKEN=secret"]

    def test_failed_save_does_not_raise(self, tmp_path, sample_favourite):
        with patch("models.FAVOURITES_PATH", str(tmp_path / "missing" / "f.json")):
            save_favourites([sample_favourite])

    def test_typographic_apostrophe(self):
        assert normalize("Porte d\u2019Orléans") == normalize("Porte d'Orléans")
