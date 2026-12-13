"""The throttle: settings, the interval, and what counts as the client having moved."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import stubs  # noqa: E402

stubs.install()

from custom_components.unifi_room_presence.settings import Settings, parse_settings  # noqa: E402
from custom_components.unifi_room_presence.staleness import ClientSeen  # noqa: E402
from custom_components.unifi_room_presence.throttle import interval  # noqa: E402

S = Settings()  # steps 60/30, 300/120, 900/600; max 300; power save x2; night x4


def test_no_limit_below_the_first_step_and_with_unknown_age():
    assert interval(0, S, False, False) == 0
    assert interval(59.9, S, False, False) == 0
    assert interval(None, S, False, False) == 0


def test_the_last_step_reached_sets_the_interval():
    assert interval(60, S, False, False) == 30
    assert interval(299, S, False, False) == 30
    assert interval(300, S, False, False) == 120
    assert interval(899, S, False, False) == 120
    assert interval(900, S, False, False) == 300  # 600 capped at 300


def test_power_save_and_night_stretch_the_steps_and_multiply():
    assert interval(100, S, False, True) == 60
    assert interval(100, S, True, False) == 120
    assert interval(100, S, True, True) == 240
    assert interval(400, S, True, True) == 300  # 960 capped


def test_a_max_of_zero_is_no_cap_and_no_steps_is_off():
    s = parse_settings({"settings": {"throttle_max": 0}})
    assert interval(1000, s, True, True) == 600 * 4 * 2
    off = parse_settings({"settings": {"throttle_steps": []}})
    assert interval(1000, off, False, False) == 0


def test_steps_are_read_sorted_and_bad_entries_are_ignored():
    said = []
    s = parse_settings(
        {"settings": {"throttle_steps": [{"after": 300, "every": 90}, {"after": 30, "every": 10},
                                           {"after": 5}, {"after": 5, "every": 0}]}},
        said.append,
    )
    assert s.throttle_steps == ((30.0, 10.0), (300.0, 90.0))
    assert len(said) == 2


def test_bad_values_fall_back():
    said = []
    s = parse_settings({"settings": {"throttle_power_save_factor": 0.5, "throttle_max": -1,
                                      "throttle_steps": "often"}}, said.append)
    assert (s.throttle_power_save_factor, s.throttle_max) == (2.0, 300.0)
    assert s.throttle_steps == Settings().throttle_steps
    assert len(said) == 3


def test_a_small_signal_wobble_does_not_count_as_moving():
    seen = ClientSeen()
    seen.observe(100.0, "ap1", -50, radio="na", delta=3)
    seen.observe(110.0, "ap1", -52, radio="na", delta=3)
    assert seen.signal_changed == 110.0  # the signal did differ
    assert seen.moved == 100.0  # but not by 3 dB
    seen.observe(120.0, "ap1", -53, radio="na", delta=3)
    assert seen.moved == 120.0  # 3 dB from where it last moved
    seen.observe(130.0, "ap1", -54, radio="na", delta=3)
    assert seen.moved == 120.0


def test_a_slow_drift_adds_up():
    seen = ClientSeen()
    seen.observe(0.0, "ap1", -50, radio="na", delta=3)
    for t, sig in ((10.0, -51), (20.0, -52), (30.0, -53)):
        seen.observe(t, "ap1", sig, radio="na", delta=3)
    assert seen.moved == 30.0


def test_an_ap_or_radio_change_always_moves_it():
    seen = ClientSeen()
    seen.observe(0.0, "ap1", -50, radio="na", delta=3)
    seen.observe(10.0, "ap1", -50, radio="6e", delta=3)
    assert (seen.moved, seen.radio_changed) == (10.0, 10.0)
    seen.observe(20.0, "ap2", -50, radio="6e", delta=3)
    assert (seen.moved, seen.ap_changed) == (20.0, 20.0)
    assert seen.changed == 20.0


def test_the_same_report_again_changes_nothing():
    seen = ClientSeen()
    seen.observe(0.0, "ap1", -50, radio="na", delta=3)
    seen.observe(500.0, "ap1", -50, radio="na", delta=3)
    assert (seen.report, seen.moved, seen.signal_changed) == (500.0, 0.0, 0.0)
