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


# --- radio and penalty on a band --------------------------------------------

RADIO_BLOCK = {
    "access_points": {
        "hallway": {
            "signal_bands": [
                {"min": -60, "rooms": ["hallway", "garage"]},
                {"rooms": ["garage"]},
                {"radio": "6ghz", "min": -65, "rooms": ["hallway"], "penalty": 10},
                {"radio": "6ghz", "min": -50, "rooms": ["dining room"]},
            ]
        }
    }
}


def _radio_rooms(radio, signal):
    return ap.band_rooms(
        ap.parse_access_points(RADIO_BLOCK), "hallway", signal, canonical=canonical, radio=radio
    )


def test_parse_radio_and_penalty():
    parsed = ap.parse_access_points(RADIO_BLOCK)["hallway"]
    assert parsed.bands == (
        ap.Band(-60.0, ("hallway", "garage")),
        ap.Band(None, ("garage",)),
        ap.Band(-50.0, ("dining room",), "6e", 0),
        ap.Band(-65.0, ("hallway",), "6e", 10),
    )


def test_a_client_on_a_radio_with_bands_uses_only_those():
    assert _radio_rooms("6e", -40) == ("dining room",)
    assert _radio_rooms("6e", -55) == ("hallway",)
    assert _radio_rooms("6e", -70) == ()  # no 6 GHz band reaches: nothing, not the plain bands


def test_other_radios_use_the_bands_without_a_radio():
    assert _radio_rooms("na", -55) == ("hallway", "garage")
    assert _radio_rooms("ng", -80) == ("garage",)
    assert _radio_rooms(None, -55) == ("hallway", "garage")


def test_the_edge_only_looks_at_bands_of_the_same_radio():
    config = ap.parse_access_points(RADIO_BLOCK)["hallway"]
    assert ap.match_band(config, -64, "6e").edge is True  # 1 dB above its -65 floor
    assert ap.match_band(config, -55, "6e").edge is False  # not near -65 or -50
    assert ap.match_band(config, -62, "na").edge is True  # 2 dB below the plain -60 band
    assert ap.match_band(config, -50, "6e").penalty == 0
    assert ap.match_band(config, -60, "6e").penalty == 10


def test_bad_radio_and_penalty_are_warned():
    messages = []
    parsed = ap.parse_access_points(
        {
            "access_points": {
                "hallway": {
                    "signal_bands": [
                        {"radio": "7ghz", "rooms": ["hallway"]},
                        {"min": -50, "rooms": ["garage"], "penalty": "lots"},
                        {"min": -60, "rooms": ["garage"], "penalty": -5},
                        {"min": -70, "rooms": ["garage"], "radio": "2.4GHz", "penalty": 7.4},
                    ]
                }
            }
        },
        messages.append,
    )
    assert parsed["hallway"].bands == (
        ap.Band(-50.0, ("garage",)),
        ap.Band(-60.0, ("garage",)),
        ap.Band(-70.0, ("garage",), "ng", 7),
    )
    assert len(messages) == 3


def test_one_catch_all_per_radio():
    messages = []
    parsed = ap.parse_access_points(
        {
            "access_points": {
                "hallway": {
                    "signal_bands": [
                        {"rooms": ["a"]},
                        {"rooms": ["b"]},
                        {"radio": "5ghz", "rooms": ["c"]},
                    ]
                }
            }
        },
        messages.append,
    )
    assert parsed["hallway"].bands == (ap.Band(None, ("a",)), ap.Band(None, ("c",), "na", 0))
    assert len(messages) == 1
