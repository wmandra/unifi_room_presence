"""Unit tests for the room options."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import yaml

_PATH = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "unifi_room_presence"
    / "rooms.py"
)
_SPEC = importlib.util.spec_from_file_location("rooms", _PATH)
rooms = importlib.util.module_from_spec(_SPEC)
sys.modules["rooms"] = rooms
_SPEC.loader.exec_module(rooms)

EXAMPLE = """
rooms:
  Basement:
    occupancy_sensor: binary_sensor.room_presence_basement
    loiter: true
    gated_by: [stairs, {room: kitchen, margin: 10, trap_after: 120}]
    hints:
      - {entity: binary_sensor.room_presence_basement, state: on}
      - {entity: media_player.tv, state: playing}
  master bathroom:
    must_be_on: yes
    single_occupancy: true
    ap_priority: {primary: [master bedroom], secondary: [back room, hallway]}
  dining room:
    special_purpose: {active_when: binary_sensor.family_holiday, gathers_in: great room, gathers_from: [hallway, front foyer]}
  stairs:
"""


def load(text=EXAMPLE):
    return yaml.safe_load(text)


def test_parse_the_example():
    cfg = rooms.parse_rooms(load())
    basement = cfg.get("basement")
    assert basement.name == "Basement"
    assert basement.occupancy_sensor == "binary_sensor.room_presence_basement"
    assert basement.loiter and not basement.must_be_on and not basement.single_occupancy
    assert basement.gated_by == (rooms.Gate("stairs"), rooms.Gate("kitchen", 10, 120))
    assert basement.hints == (
        rooms.Hint("binary_sensor.room_presence_basement", "on"),
        rooms.Hint("media_player.tv", "playing"),
    )
    bath = cfg.get("master bathroom")
    assert bath.must_be_on and bath.single_occupancy
    assert bath.ap_primary == ("master bedroom",)
    assert bath.ap_secondary == ("back room", "hallway")
    dining = cfg.get("dining room")
    assert dining.special_purpose == rooms.SpecialPurpose(
        "binary_sensor.family_holiday", "great room", ("hallway", "front foyer")
    )
    stairs = cfg.get("stairs")
    assert stairs == rooms.RoomConfig(name="stairs")


def test_lookup_ignores_case_and_space():
    cfg = rooms.parse_rooms(load())
    assert cfg.get("BASEMENT") is cfg.get(" basement ")
    assert cfg.get("attic") is None and cfg.get(None) is None


def test_sensors_lists_every_occupancy_sensor():
    cfg = rooms.parse_rooms(load())
    assert cfg.sensors == {"binary_sensor.room_presence_basement"}


def test_unquoted_on_in_a_hint_is_the_string_on():
    assert rooms.state_text(True) == "on"
    assert rooms.state_text(False) == "off"
    assert rooms.state_text(" Playing ") == "playing"


def test_no_block():
    assert not rooms.parse_rooms(None)
    assert not rooms.parse_rooms({"rooms": None})
    assert rooms.parse_rooms({"rooms": None}).sensors == frozenset()


def test_bad_options_warn_and_are_skipped():
    messages = []
    cfg = rooms.parse_rooms(load("""
rooms:
  kitchen:
    occupancy_sensor: not an entity
    colour: red
    gated_by: [{room: x, margin: soon}, {margin: 3}]
    hints: [{entity: media_player.tv}, {entity: bad id, state: on}, text]
    special_purpose: {gathers_in: great room}
    ap_priority: [hallway]
"""), messages.append)
    kitchen = cfg.get("kitchen")
    assert kitchen == rooms.RoomConfig(name="kitchen")
    assert len(messages) == 9
