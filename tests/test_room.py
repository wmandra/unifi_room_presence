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
