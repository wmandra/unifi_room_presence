"""Unit tests for the per-person configuration parser."""

from __future__ import annotations

import importlib.util
from pathlib import Path

_PATH = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "unifi_room_presence"
    / "people.py"
)
_SPEC = importlib.util.spec_from_file_location("people", _PATH)
people = importlib.util.module_from_spec(_SPEC)
import sys  # noqa: E402

sys.modules["people"] = people  # dataclasses need the module registered
_SPEC.loader.exec_module(people)


def test_full_block():
    parsed = people.parse_people(
        {
            "people": {
                "person.alice": {
                    "bedroom": "master bedroom",
                    "almost_never": ["east bedroom", "basement"],
                    "night_avoid": ["back room"],
                }
            }
        }
    )
    alice = parsed["person.alice"]
    assert alice.bedroom == "master bedroom"
    assert alice.almost_never == ("east bedroom", "basement")
    assert alice.night_avoid == ("back room",)


def test_missing_parts_default_to_empty():
    parsed = people.parse_people({"people": {"person.bob": {"almost_never": ["garage"]}}})
    bob = parsed["person.bob"]
    assert bob.bedroom is None
    assert bob.night_avoid == ()
    assert bob.almost_never == ("garage",)


def test_empty_and_missing_blocks():
    assert people.parse_people(None) == {}
    assert people.parse_people({}) == {}
    assert people.parse_people({"people": None}) == {}
    assert people.parse_people({"people": {"person.x": None}})["person.x"] == (
        people.PersonConfig()
    )


def test_single_string_strip_and_blank_values():
    parsed = people.parse_people(
        {"people": {"person.y": {"bedroom": "  ", "almost_never": " garage ", "night_avoid": ["", " "]}}}
    )
    y = parsed["person.y"]
    assert y.bedroom is None
    assert y.almost_never == ("garage",)
    assert y.night_avoid == ()


def test_keys_are_lowercased_and_attributes_are_plain_lists():
    parsed = people.parse_people({"people": {"Person.Carol": {"bedroom": "hall"}}})
    assert list(parsed) == ["person.carol"]
    attrs = parsed["person.carol"].as_attributes()
    assert attrs == {"bedroom": "hall", "almost_never": [], "night_avoid": []}
