"""Unit tests for the signal bands."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_PATH = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "unifi_room_presence"
    / "bands.py"
)
_SPEC = importlib.util.spec_from_file_location("bands", _PATH)
bands = importlib.util.module_from_spec(_SPEC)
sys.modules["bands"] = bands
_SPEC.loader.exec_module(bands)

AREAS = {"hallway": "Hallway", "garage": "Garage", "dining room": "Dining Room"}


def canonical(name):
    return AREAS.get(name.strip().lower())


BLOCK = {
    "signal_bands": {
        "hallway": [
            {"rooms": ["front porch", "basement"]},
            {"min": -60, "rooms": ["front foyer"]},
            {"min": -44, "rooms": ["hallway", "bathroom"]},
        ],
        "garage": [{"rooms": ["garage"]}],
    }
}


def _rooms(area, signal):
    parsed = bands.parse_bands(BLOCK)
    return bands.band_rooms(parsed, area, signal, canonical=canonical)


def test_strongest_band_first_whatever_the_order_written():
    assert _rooms("hallway", -40) == ("hallway", "bathroom")
    assert _rooms("hallway", -44) == ("hallway", "bathroom")
    assert _rooms("hallway", -45) == ("front foyer",)
    assert _rooms("hallway", -60) == ("front foyer",)
    assert _rooms("hallway", -61) == ("front porch", "basement")


def test_missing_signal_counts_as_strongest():
    assert _rooms("hallway", None) == ("hallway", "bathroom")


def test_catch_all_alone():
    assert _rooms("garage", -90) == ("garage",)


def test_area_without_bands_or_unknown_area():
    assert _rooms("dining room", -50) == ()
    assert _rooms("nowhere", -50) == ()
    assert _rooms(None, -50) == ()


def test_area_match_ignores_case():
    assert _rooms("Hallway", -40) == ("hallway", "bathroom")


def test_no_catch_all_means_no_match_when_too_weak():
    parsed = bands.parse_bands({"signal_bands": {"hallway": [{"min": -50, "rooms": ["a"]}]}})
    assert bands.band_rooms(parsed, "hallway", -70, canonical=canonical) == ()


def test_bad_entries_warn_and_are_skipped():
    messages = []
    parsed = bands.parse_bands(
        {"signal_bands": {"hallway": [
            {"min": "x", "rooms": ["a"]},
            {"min": -50},
            {"min": -50, "rooms": ["b"], "extra": 1},
            "text",
            {"rooms": ["c"]},
            {"rooms": ["d"]},
        ]}},
        messages.append,
    )
    assert parsed["hallway"] == (bands.Band(None, ("c",)),)
    assert len(messages) == 5


def test_no_block():
    assert bands.parse_bands(None) == {}
    assert bands.parse_bands({}) == {}
