"""Unit tests for how stale a client's data is."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import stubs  # noqa: E402

stubs.install()

from custom_components.unifi_room_presence import staleness as st  # noqa: E402
from custom_components.unifi_room_presence.settings import Settings, parse_settings  # noqa: E402

NOW = 10_000.0


def _seen(report=0.0, signal=0.0, ap=0.0):
    seen = st.ClientSeen()
    seen.reset(NOW)
    seen.report, seen.signal_changed, seen.ap_changed = NOW - report, NOW - signal, NOW - ap
    return seen


def test_new_data_is_ok():
    assert st.status(_seen(), NOW, Settings(), False) == "ok"


def test_the_first_limit_that_applies_decides():
    s = Settings()  # update 90, signal 300, ap off
    assert st.status(_seen(report=100, signal=500), NOW, s, False) == "stale update"
    assert st.status(_seen(report=10, signal=500), NOW, s, False) == "stale signal"
    assert st.status(_seen(report=10, signal=10, ap=99999), NOW, s, False) == "ok"  # ap check is off
    on = Settings(stale_ap_after=3600)
    assert st.status(_seen(report=10, signal=10, ap=4000), NOW, on, False) == "stale ap"


def test_a_limit_of_zero_turns_its_check_off():
    s = Settings(stale_update_after=0, stale_signal_after=0)
    assert st.status(_seen(report=99999, signal=99999), NOW, s, False) == "ok"


def test_at_night_the_limits_are_multiplied():
    s = Settings()  # factor 4: update 360, signal 1200
    assert st.status(_seen(report=100), NOW, s, True) == "ok"
    assert st.status(_seen(report=400), NOW, s, True) == "stale update"
    assert st.status(_seen(signal=1000), NOW, s, True) == "ok"
    assert st.status(_seen(signal=1300), NOW, s, True) == "stale signal"


def test_a_report_with_the_same_values_is_not_a_change():
    seen = st.ClientSeen()
    seen.observe(100.0, "ap1", -50)
    seen.observe(130.0, "ap1", -50)  # same news
    assert (seen.report, seen.signal_changed, seen.ap_changed) == (130.0, 100.0, 100.0)
    seen.observe(160.0, "ap1", -52)  # the signal differs
    assert (seen.report, seen.signal_changed, seen.ap_changed) == (160.0, 160.0, 100.0)
    seen.observe(190.0, "ap2", -52)  # the AP differs
    assert (seen.report, seen.signal_changed, seen.ap_changed) == (190.0, 160.0, 190.0)


def test_the_first_report_after_a_reload_can_take_the_controllers_last_seen():
    seen = st.ClientSeen()
    seen.observe(1000.0, "ap1", -50, reported=950.0)
    assert (seen.report, seen.signal_changed, seen.ap_changed) == (950.0, 1000.0, 1000.0)
    other = st.ClientSeen()
    other.observe(1000.0, "ap1", -50, reported=2000.0)  # in the future: ignored
    assert other.report == 1000.0


def test_a_frozen_signal_needs_max_stale_signal_and_a_day_time():
    off = Settings()  # max_stale_signal 0: never
    assert st.signal_frozen(_seen(signal=99999), NOW, off, False) is False
    s = Settings(max_stale_signal=1800)
    assert st.signal_frozen(_seen(signal=1000), NOW, s, False) is False
    assert st.signal_frozen(_seen(signal=2000), NOW, s, False) is True
    assert st.signal_frozen(_seen(signal=2000), NOW, s, True) is False  # never at night
    # No reports either: that is a stale update, not a frozen signal.
    assert st.signal_frozen(_seen(report=500, signal=2000), NOW, s, False) is False


def test_settings_are_read_and_bad_values_fall_back():
    s = parse_settings({"settings": {
        "stale_update_after": 60, "stale_signal_after": "200", "stale_ap_after": 7200,
        "stale_night_factor": 2.5, "max_stale_signal": 1800,
    }})
    assert (s.stale_update_after, s.stale_signal_after, s.stale_ap_after) == (60, 200, 7200)
    assert (s.stale_night_factor, s.max_stale_signal) == (2.5, 1800)
    d = Settings()
    assert (d.stale_update_after, d.stale_signal_after, d.stale_ap_after) == (90, 300, 0)
    assert (d.stale_night_factor, d.max_stale_signal) == (4, 0)
    warnings = []
    bad = parse_settings(
        {"settings": {"stale_night_factor": 0.5, "stale_signal_after": -5}}, warnings.append
    )
    assert bad.stale_night_factor == 4 and bad.stale_signal_after == 300
    assert len(warnings) == 2


def test_log_manual_sightings_setting():
    assert Settings().log_manual_sightings is False
    assert parse_settings({"settings": {"log_manual_sightings": True}}).log_manual_sightings
    warnings = []
    bad = parse_settings({"settings": {"log_manual_sightings": "yes"}}, warnings.append)
    assert bad.log_manual_sightings is False and len(warnings) == 1


def test_changed_is_the_later_of_the_signal_and_ap_change_and_ignores_reports():
    seen = st.ClientSeen()
    assert seen.changed is None  # nothing seen yet
    seen.observe(100.0, "ap1", -50)
    assert seen.changed == 100.0  # the first report starts both
    # The same values again: reported, but nothing changed.
    seen.observe(160.0, "ap1", -50)
    seen.observe(220.0, "ap1", -50)
    assert seen.report == 220.0 and seen.changed == 100.0
    seen.observe(280.0, "ap1", -52)  # the signal differs
    assert seen.changed == 280.0
    seen.observe(340.0, "ap2", -52)  # the AP differs
    assert seen.changed == 340.0
    seen.observe(400.0, "ap2", -52)
    assert seen.changed == 340.0
