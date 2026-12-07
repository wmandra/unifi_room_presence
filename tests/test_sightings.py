"""Unit tests for the sighting store."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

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


def test_sighting_holds_then_expires():
    store = sightings.SightingStore()
    store.report(P, "front porch", 60, now=1000)
    assert store.active(P, 1000).room == "front porch"
    assert store.active(P, 1059.9).room == "front porch"
    assert store.active(P, 1060) is None
    assert store.active(P, 2000) is None


def test_nothing_for_other_people_or_before_any_report():
    store = sightings.SightingStore()
    assert store.active(P, 0) is None
    store.report(P, "foyer", 30, now=0)
    assert store.active("person.bob", 1) is None


def test_newest_wins_while_both_are_fresh():
    store = sightings.SightingStore()
    store.report(P, "front porch", 60, now=1000)
    store.report(P, "foyer", 30, now=1010)
    assert store.active(P, 1020).room == "foyer"


def test_older_one_resumes_when_the_newer_runs_out():
    store = sightings.SightingStore()
    store.report(P, "front porch", 60, now=1000)
    store.report(P, "foyer", 30, now=1010)
    assert store.active(P, 1045).room == "front porch"  # foyer ended at 1040
    assert store.active(P, 1061) is None


def test_same_room_reported_again_extends_the_hold():
    store = sightings.SightingStore()
    store.report(P, "foyer", 30, now=0)
    store.report(P, "foyer", 30, now=25)
    assert store.active(P, 50).room == "foyer"
    assert store.active(P, 56) is None


def test_equal_times_the_later_report_wins():
    store = sightings.SightingStore()
    store.report(P, "a", 60, now=5)
    store.report(P, "b", 60, now=5)
    assert store.active(P, 6).room == "b"
