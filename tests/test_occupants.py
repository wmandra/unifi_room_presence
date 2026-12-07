"""Unit tests for who is in a room."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_PATH = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "unifi_room_presence"
    / "occupants.py"
)
_SPEC = importlib.util.spec_from_file_location("occupants", _PATH)
occ = importlib.util.module_from_spec(_SPEC)
sys.modules["occupants"] = occ
_SPEC.loader.exec_module(occ)

O = occ.Observation


def test_a_person_is_in_the_room_their_tracker_says():
    obs = [O("person.a", "Kitchen", 80, 1), O("person.b", "hallway", 90, 1)]
    assert occ.occupants("kitchen", obs) == ("person.a",)
    assert occ.occupants("Hallway", obs) == ("person.b",)
    assert occ.occupants("garage", obs) == ()


def test_most_confident_tracker_wins_then_the_latest():
    obs = [
        O("person.a", "Kitchen", 60, 5),
        O("person.a", "Garage", 80, 1),
        O("person.b", "Kitchen", 70, 1),
        O("person.b", "Garage", 70, 2),
    ]
    assert occ.winning_rooms(obs) == {"person.a": "Garage", "person.b": "Garage"}


def test_a_tracker_without_a_room_does_not_compete():
    obs = [O("person.a", None, 100, 9), O("person.a", "Kitchen", 10, 1), O("person.b", None, 50, 1)]
    assert occ.winning_rooms(obs) == {"person.a": "Kitchen"}


def test_people_are_sorted_and_counted_once():
    obs = [O("person.z", "Den", 50, 1), O("person.a", "Den", 50, 1), O("person.a", "Den", 40, 1)]
    assert occ.occupants("den", obs) == ("person.a", "person.z")


def test_no_observations():
    assert occ.occupants("den", []) == ()
