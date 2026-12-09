"""Unit tests for the per access point configuration."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_PATH = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "unifi_room_presence"
    / "access_points.py"
)
_SPEC = importlib.util.spec_from_file_location("access_points", _PATH)
ap = importlib.util.module_from_spec(_SPEC)
sys.modules["access_points"] = ap
_SPEC.loader.exec_module(ap)

AREAS = {"hallway": "Hallway", "garage": "Garage", "dining room": "Dining Room"}


def canonical(name):
    return AREAS.get(name.strip().lower())


BLOCK = {
    "access_points": {
        "hallway": {
            "signal_bands": [
                {"rooms": ["front porch", "basement"]},
                {"min": -60, "rooms": ["front foyer"]},
                {"min": -44, "rooms": ["hallway", "bathroom"]},
            ],
            "fallbacks": ["master bedroom", "east bedroom"],
        },
        "garage": {"signal_bands": [{"rooms": ["garage"]}]},
    }
}


def _rooms(area, signal, block=BLOCK):
    return ap.band_rooms(ap.parse_access_points(block), area, signal, canonical=canonical)


def test_strongest_band_first_whatever_the_order_written():
    assert _rooms("hallway", -40) == ("hallway", "bathroom")
    assert _rooms("hallway", -44) == ("hallway", "bathroom")
    assert _rooms("hallway", -45) == ("front foyer",)
    assert _rooms("hallway", -60) == ("front foyer",)
    assert _rooms("hallway", -61) == ("front porch", "basement")


def test_fallbacks_are_read_in_order():
    parsed = ap.parse_access_points(BLOCK)
    assert parsed["hallway"].fallbacks == ("master bedroom", "east bedroom")
    assert parsed["garage"].fallbacks == ()


def test_fallbacks_without_bands():
    parsed = ap.parse_access_points({"access_points": {"theater": {"fallbacks": "basement"}}})
    assert parsed["theater"] == ap.AccessPointConfig((), ("basement",))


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
    block = {"access_points": {"hallway": {"signal_bands": [{"min": -50, "rooms": ["a"]}]}}}
    assert _rooms("hallway", -70, block) == ()


def test_an_explicit_empty_list_is_an_empty_band():
    messages = []
    parsed = ap.parse_access_points(
        {"access_points": {"hallway": {"signal_bands": [
            {"min": -50, "rooms": ["a"]},
            {"min": -70, "rooms": ["b"]},
            {"rooms": []},
            {"min": -90, "rooms": None},
        ]}}},
        messages.append,
    )
    assert parsed["hallway"].bands == (
        ap.Band(-50.0, ("a",)), ap.Band(-70.0, ("b",)), ap.Band(None, ()),
    )
    assert len(messages) == 1 and "no rooms" in messages[0]  # only the blank one
    assert _rooms("hallway", -75, {"access_points": {"hallway": {"signal_bands": [
        {"min": -50, "rooms": ["a"]}, {"rooms": []}]}}}) == ()


def test_bad_entries_warn_and_are_skipped():
    messages = []
    parsed = ap.parse_access_points(
        {"access_points": {"hallway": {"signal_bands": [
            {"min": "x", "rooms": ["a"]},
            {"min": -50},
            {"min": -50, "rooms": ["b"], "extra": 1},
            "text",
            {"rooms": ["c"]},
            {"rooms": ["d"]},
        ], "colour": "red"}}},
        messages.append,
    )
    assert parsed["hallway"].bands == (ap.Band(None, ("c",)),)
    assert len(messages) == 6


def test_no_block():
    assert ap.parse_access_points(None) == {}
    assert ap.parse_access_points({}) == {}
    assert ap.parse_access_points({"access_points": None}) == {}
