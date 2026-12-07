"""Unit tests for the room lookup steps."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_PATH = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "unifi_room_presence"
    / "room.py"
)
_SPEC = importlib.util.spec_from_file_location("room", _PATH)
room = importlib.util.module_from_spec(_SPEC)
sys.modules["room"] = room
_SPEC.loader.exec_module(room)

APS = {"11:22:33:44:55:66": ("UAP-Theater", "Theater"), "aa:aa": ("UAP-Hall", None)}


def _lookup(mac):
    return APS.get(mac)


def test_connected_tracker_finds_the_aps_area():
    result = room.find_room("home", {"ap_mac": "11:22:33:44:55:66"}, _lookup)
    assert result == room.RoomResult("Theater", "11:22:33:44:55:66", "UAP-Theater")


def test_tracker_not_home_returns_nothing():
    assert room.find_room("not_home", {"ap_mac": "11:22:33:44:55:66"}, _lookup) == room.RoomResult()
    assert room.find_room(None, {}, _lookup) == room.RoomResult()
    assert room.find_room("unavailable", {"ap_mac": "11:22:33:44:55:66"}, _lookup) == room.RoomResult()


def test_home_without_ap_mac_returns_nothing():
    assert room.find_room("home", {}, _lookup) == room.RoomResult()
    assert room.find_room("home", {"ap_mac": ""}, _lookup) == room.RoomResult()


def test_unknown_ap_returns_no_room_but_keeps_the_mac():
    result = room.find_room("home", {"ap_mac": "ff:ff"}, _lookup)
    assert result.room is None
    assert result.ap_mac == "ff:ff"
    assert result.ap_name is None


def test_ap_without_an_area_returns_no_room():
    result = room.find_room("home", {"ap_mac": "aa:aa"}, _lookup)
    assert result.room is None
    assert result.ap_name == "UAP-Hall"


def test_sighting_trumps_everything_including_not_home():
    result = room.find_room("not_home", {}, _lookup, sighting_room="front porch")
    assert result.room == "front porch"
    assert result.basis == "face"
    assert result.confidence == 95
    result = room.find_room(
        "home", {"ap_mac": "11:22:33:44:55:66"}, _lookup,
        sighting_room="foyer", radio_rule=lambda radio, area: "outside",
    )
    assert result.room == "foyer"


def test_radio_rule_is_step_two():
    seen = []

    def rule(radio, area):
        seen.append((radio, area))
        return "outside"

    attrs = {"ap_mac": "11:22:33:44:55:66", "radio": "ng"}
    result = room.find_room("home", attrs, _lookup, radio_rule=rule)
    assert result.room == "outside"
    assert result.basis == "radio"
    assert result.confidence == 90
    assert result.ap_name == "UAP-Theater"
    assert seen == [("ng", "Theater")]
    # Not home: the rule is not asked.
    seen.clear()
    assert room.find_room("not_home", attrs, _lookup, radio_rule=rule).room is None
    assert seen == []


def test_radio_rule_giving_nothing_falls_through_to_the_ap_area():
    attrs = {"ap_mac": "11:22:33:44:55:66", "radio": "na"}
    result = room.find_room("home", attrs, _lookup, radio_rule=lambda r, a: None)
    assert result.room == "Theater"
    assert result.basis is None


def test_no_radio_rule_means_the_step_is_skipped():
    attrs = {"ap_mac": "11:22:33:44:55:66", "radio": "ng"}
    assert room.find_room("home", attrs, _lookup).room == "Theater"


def test_signal_bands_pick_first_candidate_with_order_basis():
    seen = []

    def bands_rule(area, signal):
        seen.append((area, signal))
        return ("hallway", "bathroom")

    result = room.find_room(
        "home", {"ap_mac": "11:22:33:44:55:66", "signal": "-50"}, _lookup,
        band_rooms=bands_rule,
    )
    assert seen == [("Theater", -50.0)]
    assert (result.room, result.basis, result.confidence) == ("hallway", "order", 35)
    assert result.candidates == ("hallway", "bathroom")


def test_signal_bands_without_a_match_fall_back_to_ap_area():
    result = room.find_room(
        "home", {"ap_mac": "11:22:33:44:55:66"}, _lookup,
        band_rooms=lambda area, signal: (),
    )
    assert (result.room, result.basis) == ("Theater", None)


def test_radio_rule_beats_signal_bands():
    result = room.find_room(
        "home", {"ap_mac": "11:22:33:44:55:66"}, _lookup,
        radio_rule=lambda radio, area: "outside",
        band_rooms=lambda area, signal: ("hallway",),
    )
    assert result.basis == "radio"
