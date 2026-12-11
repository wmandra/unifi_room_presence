"""Unit tests for the room lookup steps."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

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


def _sighting(room_name, basis="sighting", confidence=99):
    return SimpleNamespace(room=room_name, basis=basis, confidence=confidence)


def test_sighting_trumps_everything_including_not_home():
    result = room.find_room(
        "not_home", {}, _lookup, sighting=_sighting("front porch", "face", 88)
    )
    assert result.room == "front porch"
    assert result.basis == "face"
    assert result.confidence == 88
    result = room.find_room(
        "home", {"ap_mac": "11:22:33:44:55:66"}, _lookup,
        sighting=_sighting("foyer"), radio_rule=lambda radio, area, signal: "outside",
    )
    assert (result.room, result.basis, result.confidence) == ("foyer", "sighting", 99)


def test_radio_rule_is_step_two():
    seen = []

    def rule(radio, area, signal):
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
    result = room.find_room("home", attrs, _lookup, radio_rule=lambda r, a, s: None)
    assert result.room == "Theater"
    assert result.basis is None


def test_no_radio_rule_means_the_step_is_skipped():
    attrs = {"ap_mac": "11:22:33:44:55:66", "radio": "ng"}
    assert room.find_room("home", attrs, _lookup).room == "Theater"


def test_placer_decides_and_gets_the_ap_fields_added():
    seen = []

    def placer(area, signal):
        seen.append((area, signal))
        return room.RoomResult("hallway", basis="gate", confidence=70, candidates=("hallway", "bathroom"))

    result = room.find_room(
        "home", {"ap_mac": "11:22:33:44:55:66", "signal": "-50"}, _lookup, placer=placer
    )
    assert seen == [("Theater", -50.0)]
    assert (result.room, result.basis, result.confidence) == ("hallway", "gate", 70)
    assert (result.ap_mac, result.ap_name) == ("11:22:33:44:55:66", "UAP-Theater")
    assert result.candidates == ("hallway", "bathroom")


def test_placer_without_a_signal_gets_none():
    seen = []
    room.find_room(
        "home", {"ap_mac": "11:22:33:44:55:66", "signal": "weak"}, _lookup,
        placer=lambda area, signal: seen.append(signal),
    )
    assert seen == [None]


def test_placer_with_nothing_falls_back_to_ap_area():
    result = room.find_room(
        "home", {"ap_mac": "11:22:33:44:55:66"}, _lookup, placer=lambda area, signal: None
    )
    assert (result.room, result.basis) == ("Theater", None)


def test_radio_rule_beats_the_placer():
    result = room.find_room(
        "home", {"ap_mac": "11:22:33:44:55:66"}, _lookup,
        radio_rule=lambda radio, area, signal: "outside",
        placer=lambda area, signal: room.RoomResult("hallway"),
    )
    assert result.basis == "radio"
