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


def test_a_client_is_checked_against_its_radio_bands_and_the_plain_ones_together():
    # 6 GHz bands: -50 dining room, -65 hallway; plain: -60 hallway+garage, then garage
    assert _radio_rooms("6e", -40) == ("dining room",)
    assert _radio_rooms("6e", -55) == ("hallway", "garage")  # plain -60 is stronger than 6 GHz -65
    assert _radio_rooms("6e", -62) == ("hallway",)  # the 6 GHz -65 band
    assert _radio_rooms("6e", -70) == ("garage",)  # falls through to the plain catch-all


def test_other_radios_use_the_bands_without_a_radio():
    assert _radio_rooms("na", -55) == ("hallway", "garage")
    assert _radio_rooms("ng", -80) == ("garage",)
    assert _radio_rooms(None, -55) == ("hallway", "garage")


def test_at_an_equal_floor_the_radio_band_goes_first_and_its_catch_all_before_the_plain_one():
    config = ap.parse_access_points(
        {
            "access_points": {
                "a": {
                    "signal_bands": [
                        {"min": -50, "rooms": ["plain"]},
                        {"radio": "6ghz", "min": -50, "rooms": ["six"]},
                        {"rooms": ["plain catch-all"]},
                        {"radio": "6ghz", "rooms": ["six catch-all"]},
                    ]
                }
            }
        }
    )["a"]
    assert [b.rooms for b in ap.bands_for(config, "6e")] == [
        ("six",),
        ("plain",),
        ("six catch-all",),
        ("plain catch-all",),
    ]
    assert [b.rooms for b in ap.bands_for(config, "na")] == [("plain",), ("plain catch-all",)]


def test_the_edge_looks_at_the_neighbours_in_the_combined_list():
    config = ap.parse_access_points(RADIO_BLOCK)["hallway"]
    # combined for 6e: -50 (6 GHz), -60 (plain), -65 (6 GHz), then the plain catch-all
    assert ap.match_band(config, -64, "6e").edge is True  # 1 dB above its -65 floor
    assert ap.match_band(config, -62, "6e").edge is True  # 2 dB below the plain -60 band
    assert ap.match_band(config, -57, "6e").edge is False  # 3 dB above -60, 7 below -50
    assert ap.match_band(config, -62, "na").edge is True  # 2 dB below the plain -60 band
    assert ap.match_band(config, -50, "6e").penalty == 0
    assert ap.match_band(config, -64, "6e").penalty == 10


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


def test_a_band_may_set_must_be_on_either_way_or_leave_it_out():
    messages = []
    parsed = ap.parse_access_points(
        {"access_points": {"hallway": {"signal_bands": [
            {"min": -49, "rooms": ["a"], "must_be_on": False},
            {"min": -60, "rooms": ["b"], "must_be_on": "yes"},
            {"min": -70, "rooms": ["c"], "must_be_on": "no"},
            {"rooms": ["d"]},
        ]}}},
        messages.append,
    )
    assert [b.must_be_on for b in parsed["hallway"].bands] == [False, True, False, None]
    assert messages == []
    match = ap.match_band(parsed["hallway"], -45)
    assert (match.rooms, match.must_be_on) == (("a",), False)
    assert ap.match_band(parsed["hallway"], -90).must_be_on is None
