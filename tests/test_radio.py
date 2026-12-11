"""Unit tests for the radio rules."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_PATH = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "unifi_room_presence"
    / "radio.py"
)
_SPEC = importlib.util.spec_from_file_location("radio", _PATH)
radio = importlib.util.module_from_spec(_SPEC)
sys.modules["radio"] = radio
_SPEC.loader.exec_module(radio)

AREAS = {"kitchen": "Kitchen", "back yard": "Back Yard", "dining room": "Dining Room",
         "front porch": "Front Porch", "theater": "Theater"}


def canonical(name):
    return AREAS.get(name.strip().lower())


def block():
    return {
        "radio": {
            "on_2_4ghz": {
                "default": "outside",
                "overrides": [
                    {"kitchen": "back yard", "must_be_on": True},
                    {"dining room": "front porch"},
                ],
            },
            "on_6ghz": {"default": "theater"},
        }
    }


def run(rules, radio_attr, ap_area, on=(), must=()):
    return radio.radio_room(
        rules, radio_attr, ap_area, canonical=canonical, sensor_on=lambda r: r in on,
        room_must_be_on=lambda r: r in must,
    )


# --- parsing -------------------------------------------------------------


def test_parse_the_example_block():
    rules = radio.parse_radio(block())
    assert set(rules) == {"on_2_4ghz", "on_6ghz"}
    ng = rules["on_2_4ghz"]
    assert ng.default == "outside"
    assert ng.overrides == (
        radio.ApRule("kitchen", "back yard", True),
        radio.ApRule("dining room", "front porch", None),
    )
    assert rules["on_6ghz"] == radio.BandRule("theater", ())


def test_no_block_means_no_rules():
    assert radio.parse_radio(None) == {}
    assert radio.parse_radio({}) == {}
    assert radio.parse_radio({"radio": None}) == {}


def test_must_be_on_is_unset_by_default_and_accepts_words():
    rules = radio.parse_radio(
        {"radio": {"on_5ghz": {"overrides": [
            {"kitchen": "back yard"},
            {"theater": "front porch", "must_be_on": "yes"},
            {"dining room": "front porch", "must_be_on": False},
        ]}}}
    )
    flags = [ap.must_be_on for ap in rules["on_5ghz"].overrides]
    assert flags == [None, True, False]
    assert rules["on_5ghz"].default is None


def test_bad_entries_are_ignored_with_a_warning():
    warnings = []
    rules = radio.parse_radio(
        {"radio": {
            "on_2_4ghz": {"overrides": [
                "kitchen",
                {"kitchen": "back yard", "theater": "x"},
                {"must_be_on": True},
                {"kitchen": ""},
                {"dining room": "front porch"},
            ]},
            "on_7ghz": {"default": "x"},
        }},
        warnings.append,
    )
    assert rules["on_2_4ghz"].overrides == (radio.ApRule("dining room", "front porch"),)
    assert "on_7ghz" not in rules
    assert len(warnings) == 5


# --- applying ------------------------------------------------------------


def test_band_without_a_block_is_skipped():
    rules = radio.parse_radio(block())
    assert run(rules, "na", "Kitchen") is None  # no on_5ghz block
    assert run(rules, None, "Kitchen") is None
    assert run(rules, "unknown", "Kitchen") is None


def test_matching_access_point_gives_its_room():
    rules = radio.parse_radio(block())
    assert run(rules, "ng", "Dining Room") == "Front Porch"


def test_must_be_on_uses_the_room_only_while_its_sensor_is_on():
    rules = radio.parse_radio(block())
    assert run(rules, "ng", "Kitchen", on={"Back Yard"}) == "Back Yard"
    assert run(rules, "ng", "Kitchen", on=()) == "outside"  # falls back to default


def test_must_be_on_off_without_a_default_skips_the_step():
    rules = radio.parse_radio(
        {"radio": {"on_2_4ghz": {"overrides": [{"kitchen": "back yard", "must_be_on": True}]}}}
    )
    assert run(rules, "ng", "Kitchen", on=()) is None
    assert run(rules, "ng", "Kitchen", on={"Back Yard"}) == "Back Yard"


def test_other_access_points_get_the_default():
    rules = radio.parse_radio(block())
    assert run(rules, "ng", "Theater") == "outside"
    assert run(rules, "ng", None) == "outside"  # AP with no area


def test_default_does_not_have_to_be_an_area_and_works_for_6ghz():
    rules = radio.parse_radio(block())
    assert run(rules, "6e", "Kitchen") == "theater"
    rules = radio.parse_radio({"radio": {"on_5ghz": {"default": "somewhere odd"}}})
    assert run(rules, "na", "Kitchen") == "somewhere odd"


def test_entries_naming_a_missing_area_are_ignored():
    rules = radio.parse_radio(
        {"radio": {"on_2_4ghz": {"default": "outside", "overrides": [
            {"kitchen": "moon base"},
            {"attic": "front porch"},
        ]}}}
    )
    assert run(rules, "ng", "Kitchen") == "outside"
    assert run(rules, "ng", "Attic") == "outside"


def test_area_names_match_regardless_of_case():
    rules = radio.parse_radio(
        {"radio": {"on_2_4ghz": {"overrides": [{"KITCHEN": "Back Yard"}]}}}
    )
    assert run(rules, "ng", "kitchen") == "Back Yard"


def test_without_a_default_only_the_listed_access_points_apply():
    rules = radio.parse_radio(
        {"radio": {"on_2_4ghz": {"overrides": [{"kitchen": "back yard"}]}}}
    )
    assert rules["on_2_4ghz"].default is None
    assert run(rules, "ng", "Kitchen") == "Back Yard"
    # Any other access point: the step gives nothing, so later steps run.
    assert run(rules, "ng", "Dining Room") is None
    assert run(rules, "ng", "Theater") is None
    assert run(rules, "ng", None) is None


def test_with_a_default_every_other_access_point_gets_it():
    rules = radio.parse_radio(
        {"radio": {"on_2_4ghz": {"default": "outside",
                                 "overrides": [{"kitchen": "back yard"}]}}}
    )
    assert run(rules, "ng", "Kitchen") == "Back Yard"
    assert run(rules, "ng", "Dining Room") == "outside"


def test_entry_without_must_be_on_inherits_the_rooms_setting():
    rules = radio.parse_radio(
        {"radio": {"on_2_4ghz": {"default": "outside",
                                 "overrides": [{"kitchen": "back yard"}]}}}
    )
    # The room has must_be_on: the sensor decides.
    assert run(rules, "ng", "Kitchen", on=(), must={"Back Yard"}) == "outside"
    assert run(rules, "ng", "Kitchen", on={"Back Yard"}, must={"Back Yard"}) == "Back Yard"
    # The room does not: the sensor is not looked at.
    assert run(rules, "ng", "Kitchen", on=(), must=()) == "Back Yard"


def test_entry_must_be_on_overrides_the_room_either_way():
    rules = radio.parse_radio(
        {"radio": {"on_2_4ghz": {"default": "outside", "overrides": [
            {"kitchen": "back yard", "must_be_on": False},
            {"dining room": "front porch", "must_be_on": True},
        ]}}}
    )
    # false ignores the sensor even if the room has must_be_on
    assert run(rules, "ng", "Kitchen", on=(), must={"Back Yard"}) == "Back Yard"
    # true forces the test even if the room does not
    assert run(rules, "ng", "Dining Room", on=(), must=()) == "outside"
    assert run(rules, "ng", "Dining Room", on={"Front Porch"}, must=()) == "Front Porch"


# --- min_signal ------------------------------------------------------------


def signal_rules():
    return radio.parse_radio(
        {
            "radio": {
                "on_6ghz": {
                    "overrides": [
                        {"kitchen": "back yard", "min_signal": -65},
                        {"dining room": "front porch"},
                    ]
                }
            }
        }
    )


def run_signal(rules, ap_area, signal):
    return radio.radio_room(
        rules, "6e", ap_area, signal=signal, canonical=canonical,
        sensor_on=lambda r: False,
    )


def test_parse_min_signal():
    rules = signal_rules()
    assert rules["on_6ghz"].overrides == (
        radio.ApRule("kitchen", "back yard", None, -65.0),
        radio.ApRule("dining room", "front porch", None, None),
    )


def test_min_signal_applies_only_when_strong_enough():
    rules = signal_rules()
    assert run_signal(rules, "Kitchen", -50) == "Back Yard"
    assert run_signal(rules, "Kitchen", -65) == "Back Yard"  # the limit counts
    assert run_signal(rules, "Kitchen", -66) is None  # too weak: step skipped
    assert run_signal(rules, "Kitchen", None) is None  # no signal: skipped


def test_entry_without_min_signal_ignores_the_signal():
    rules = signal_rules()
    assert run_signal(rules, "Dining Room", -90) == "Front Porch"
    assert run_signal(rules, "Dining Room", None) == "Front Porch"


def test_skipped_entry_falls_to_default():
    rules = radio.parse_radio(
        {"radio": {"on_6ghz": {"default": "theater",
                               "overrides": [{"kitchen": "back yard", "min_signal": -65}]}}}
    )
    assert run_signal(rules, "Kitchen", -80) == "theater"


def test_bad_min_signal_is_warned_and_skipped():
    messages = []
    rules = radio.parse_radio(
        {"radio": {"on_6ghz": {"overrides": [{"kitchen": "back yard", "min_signal": "strong"}]}}},
        messages.append,
    )
    assert rules["on_6ghz"].overrides == ()
    assert any("min_signal" in m for m in messages)
