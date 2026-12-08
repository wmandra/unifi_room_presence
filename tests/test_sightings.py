"""Unit tests for sightings: the configuration, the call rules and the store."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_PATH = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "unifi_room_presence"
    / "sightings.py"
)
_SPEC = importlib.util.spec_from_file_location("sightings", _PATH)
sightings = importlib.util.module_from_spec(_SPEC)
sys.modules["sightings"] = sightings
_SPEC.loader.exec_module(sightings)

P = "person.alice"

HOUSE = {
    "sightings": [
        {"name": "face", "type": "sighting", "threshold": 60, "hold": 120,
         "rooms": ["front porch", "Foyer"]},
        {"name": "tag", "threshold": 50, "rooms": ["foyer"]},
        {"name": "garage_cam", "type": "hint", "threshold": 70, "rooms": "garage"},
        {"name": "any_cam", "rooms": ["den"]},
    ],
    "rooms": {
        "foyer": {"sightings": {"tag": {"threshold": 40}, "face": {"hold": 30}}},
        "den": None,
    },
}


def cfg(block=HOUSE):
    return sightings.parse_sightings(block)


def call(config, now=1000, **kw):
    kw.setdefault("basis", None)
    kw.setdefault("room", "foyer")
    kw.setdefault("confidence", None)
    kw.setdefault("hold", None)
    return sightings.accept(config, now=now, **kw)


# ----------------------------------------------------------- configuration


def test_a_missing_block_is_an_empty_configuration():
    assert cfg(None).sources == {}
    assert cfg({}).sources == {}
    assert cfg({"sightings": None}).sources == {}


def test_sources_are_parsed_with_their_defaults():
    config = cfg()
    face = config.sources["face"]
    assert (face.type, face.threshold, face.hold) == ("sighting", 60, 120)
    assert config.sources["tag"].type == "sighting"
    assert config.sources["garage_cam"].rooms == ("garage",)
    # The default threshold of a configured source is 1.
    assert config.sources["any_cam"].threshold == 1
    assert config.sources["any_cam"].hold is None


@pytest.mark.parametrize(
    "block, text",
    [
        ({"sightings": {"name": "face"}}, "list"),
        ({"sightings": ["face"]}, "mapping"),
        ({"sightings": [{"rooms": ["a"]}]}, "needs a name"),
        ({"sightings": [{"name": "Face", "rooms": ["a"]}]}, "lowercase"),
        ({"sightings": [{"name": "face cam", "rooms": ["a"]}]}, "lowercase"),
        ({"sightings": [{"name": "sensor", "rooms": ["a"]}]}, "room finder"),
        ({"sightings": [{"name": "gate", "rooms": ["a"]}]}, "room finder"),
        ({"sightings": [{"name": "sighting", "rooms": ["a"]}]}, "room finder"),
        ({"sightings": [{"name": "manual", "rooms": ["a"]}]}, "room finder"),
        ({"sightings": [{"name": "a", "rooms": ["a"]}] * 2}, "twice"),
        ({"sightings": [{"name": "a", "type": "bypass", "rooms": ["a"]}]}, "type"),
        ({"sightings": [{"name": "a", "rooms": ["a"], "colour": 1}]}, "unknown option"),
        ({"sightings": [{"name": "a"}]}, "rooms"),
        ({"sightings": [{"name": "a", "rooms": []}]}, "rooms"),
        ({"sightings": [{"name": "a", "rooms": ["a"], "threshold": 0}]}, "between 1 and 99"),
        ({"sightings": [{"name": "a", "rooms": ["a"], "threshold": 100}]}, "between 1 and 99"),
        ({"sightings": [{"name": "a", "rooms": ["a"], "threshold": 50.5}]}, "whole"),
        ({"sightings": [{"name": "a", "rooms": ["a"], "threshold": "high"}]}, "number"),
        ({"sightings": [{"name": "a", "rooms": ["a"], "threshold": True}]}, "number"),
        ({"sightings": [{"name": "a", "rooms": ["a"], "hold": 0}]}, "hold"),
        ({"sightings": [{"name": "a", "rooms": ["a"], "hold": 4000}]}, "hold"),
    ],
)
def test_a_wrong_sources_block_fails_the_load(block, text):
    with pytest.raises(sightings.SightingConfigError, match=text):
        cfg(block)


@pytest.mark.parametrize(
    "room, override, text",
    [
        ("foyer", {"nobody": {"threshold": 5}}, "not a source"),
        ("foyer", {"tag": {"type": "hint"}}, "only set threshold and hold"),
        ("foyer", {"tag": {"rooms": ["a"]}}, "only set threshold and hold"),
        ("foyer", {"tag": {"threshold": 100}}, "between 1 and 99"),
        ("foyer", {"tag": {"threshold": 0}}, "between 1 and 99"),
        ("foyer", {"tag": {"hold": 0}}, "hold"),
        ("foyer", {"tag": 5}, "mapping"),
        ("den", {"tag": {"threshold": 40}}, "not set up for this room"),
        ("foyer", "tag", "map a source name"),
    ],
)
def test_a_wrong_room_override_fails_the_load(room, override, text):
    block = {**HOUSE, "rooms": {room: {"sightings": override}}}
    with pytest.raises(sightings.SightingConfigError, match=text):
        cfg(block)


def test_an_override_with_no_values_is_fine():
    block = {**HOUSE, "rooms": {"foyer": {"sightings": {"tag": None}}}}
    assert cfg(block).overrides[("foyer", "tag")] == sightings.Override()


def test_the_reserved_names_include_every_finder_basis():
    # The finder gives these names its own meaning (see finder.BASE_CONFIDENCE).
    for name in (
        "sensor", "claim", "single", "pruned", "hints", "context", "habit",
        "gate", "night", "occupied", "loiter", "fallback", "order", "no_match", "radio",
    ):
        assert name in sightings.FINDER_BASES


# --------------------------------------------------------------- the call


def test_a_call_with_no_basis_is_a_sighting_at_99_with_the_default_hold():
    got = call(cfg(), basis=None, room="Foyer")
    assert (got.room, got.basis, got.confidence, got.qualifies) == ("Foyer", "sighting", 99, True)
    assert (got.set_at, got.expires_at) == (1000, 1060)


def test_an_unconfigured_basis_is_a_sighting_source_with_a_threshold_of_50():
    config = cfg()
    got = call(config, basis="lidar", room="attic", confidence=50)
    assert (got.basis, got.confidence, got.qualifies) == ("lidar", 50, True)
    got = call(config, basis="Lidar ", room="attic", confidence=49)
    assert (got.basis, got.confidence, got.qualifies) == ("lidar", 49, False)
    assert got.expires_at == 1060  # any room, the default hold


def test_manual_is_always_100_and_always_decides():
    got = call(cfg(), basis="manual", confidence=3, hold=15)
    assert (got.basis, got.confidence, got.qualifies, got.expires_at) == ("manual", 100, True, 1015)
    assert call(cfg(), basis="manual", confidence=0).confidence == 100


def test_a_finder_basis_is_refused_in_a_call():
    with pytest.raises(sightings.SightingCallError, match="room finder"):
        call(cfg(), basis="gate")
    with pytest.raises(sightings.SightingCallError):
        call(cfg(), basis="Sensor")


def test_a_configured_source_is_refused_in_a_room_it_is_not_set_up_for():
    with pytest.raises(sightings.SightingCallError, match="not set up for"):
        call(cfg(), basis="face", room="back yard")
    assert call(cfg(), basis="face", room="FRONT PORCH", confidence=70) is not None


def test_a_sighting_source_sets_the_room_from_its_threshold_and_below_it_is_a_hint():
    config = cfg()
    got = call(config, basis="face", room="front porch", confidence=60)
    assert (got.confidence, got.qualifies, got.expires_at) == (60, True, 1120)
    got = call(config, basis="face", room="front porch", confidence=59)
    assert (got.confidence, got.qualifies) == (59, False)  # stored, hint only


def test_a_hint_source_is_dropped_below_its_threshold_and_never_decides():
    config = cfg()
    assert call(config, basis="garage_cam", room="garage", confidence=69) is None
    got = call(config, basis="garage_cam", room="garage", confidence=70)
    assert (got.confidence, got.qualifies) == (70, False)


def test_a_zero_or_negative_confidence_is_ignored_for_every_type():
    config = cfg()
    for basis, room in (("face", "foyer"), ("garage_cam", "garage"), ("lidar", "den"), (None, "den")):
        assert call(config, basis=basis, room=room, confidence=0) is None
        assert call(config, basis=basis, room=room, confidence=-5) is None


def test_an_error_comes_before_a_zero_confidence_is_ignored():
    with pytest.raises(sightings.SightingCallError):
        call(cfg(), basis="face", room="back yard", confidence=0)


def test_confidence_above_99_counts_as_99_and_is_never_100():
    assert call(cfg(), confidence=255).confidence == 99
    assert call(cfg(), confidence=99.4).confidence == 99
    assert call(cfg(), confidence=100).confidence == 99


def test_a_room_overrides_the_threshold_and_hold_of_a_source():
    config = cfg()
    # tag has a threshold of 50, the foyer lowers it to 40.
    assert call(config, basis="tag", confidence=45).qualifies is True
    # face holds for 120 seconds, the foyer shortens it to 30.
    got = call(config, basis="face", confidence=80)
    assert got.expires_at == 1030
    assert call(config, basis="face", room="front porch", confidence=80).expires_at == 1120


def test_a_hold_in_the_call_beats_the_configuration():
    assert call(cfg(), basis="face", room="front porch", confidence=80, hold=7).expires_at == 1007


# -------------------------------------------------------------- the store


def entry(room, confidence, set_at, hold=60, qualifies=True, basis="face"):
    return sightings.Sighting(room, basis, confidence, qualifies, set_at, set_at + hold)


def test_a_sighting_holds_then_is_purged():
    store = sightings.SightingStore()
    store.report(P, entry("front porch", 90, 1000))
    assert store.best(P, 1000).room == "front porch"
    assert store.best(P, 1059.9).room == "front porch"
    assert store.best(P, 1060) is None
    assert store.entries(P, 2000) == []


def test_nothing_for_other_people_or_before_any_report():
    store = sightings.SightingStore()
    assert store.best(P, 0) is None
    store.report(P, entry("foyer", 90, 0))
    assert store.best("person.bob", 1) is None
    assert store.hint_rooms("person.bob", 1) == []


def test_the_highest_confidence_wins_and_a_weaker_later_one_has_no_effect():
    store = sightings.SightingStore()
    store.report(P, entry("front porch", 90, 1000))
    store.report(P, entry("back yard", 30, 1010))
    assert store.best(P, 1020).room == "front porch"
    assert store.hint_rooms(P, 1020) == ["front porch", "back yard"]


def test_the_newest_wins_a_tie_and_a_stronger_later_one_wins():
    store = sightings.SightingStore()
    store.report(P, entry("a", 80, 1000))
    store.report(P, entry("b", 80, 1010))
    assert store.best(P, 1020).room == "b"
    store.report(P, entry("c", 95, 1015))
    assert store.best(P, 1020).room == "c"


def test_a_repeat_in_the_same_room_keeps_it_past_the_first_expiry():
    store = sightings.SightingStore()
    store.report(P, entry("front porch", 90, 1000))
    store.report(P, entry("front porch", 40, 1050))
    assert store.best(P, 1070).room == "front porch"
    assert store.best(P, 1120) is None


def test_the_next_one_takes_over_when_the_strongest_expires():
    store = sightings.SightingStore()
    store.report(P, entry("front porch", 90, 1000, hold=30))
    store.report(P, entry("foyer", 70, 1010, hold=60))
    assert store.best(P, 1020).room == "front porch"
    assert store.best(P, 1031).room == "foyer"


def test_a_weak_sighting_is_not_step_0_but_is_a_hint_after_the_strong_one_expires():
    store = sightings.SightingStore()
    store.report(P, entry("front porch", 90, 1000, hold=30))
    store.report(P, entry("back yard", 30, 1010, hold=60, qualifies=False))
    assert store.best(P, 1020).room == "front porch"
    assert store.best(P, 1031) is None
    assert store.hint_rooms(P, 1031) == ["back yard"]
    assert store.hint_rooms(P, 1071) == []


def test_hint_rooms_are_ranked_by_confidence_then_newest_without_repeats():
    store = sightings.SightingStore()
    store.report(P, entry("a", 50, 1000, qualifies=False))
    store.report(P, entry("b", 50, 1005, qualifies=False))
    store.report(P, entry("c", 70, 1001, qualifies=False))
    store.report(P, entry("A", 20, 1006, qualifies=False))
    assert store.hint_rooms(P, 1010) == ["c", "b", "a"]


def test_manual_beats_every_other_sighting():
    store = sightings.SightingStore()
    store.report(P, entry("front porch", 99, 1000))
    store.report(P, sightings.Sighting("den", "manual", 100, True, 990, 1050))
    assert store.best(P, 1010).room == "den"
