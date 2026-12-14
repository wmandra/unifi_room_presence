"""Unit tests for the global settings."""

from __future__ import annotations

import importlib.util
import sys
from datetime import time
from pathlib import Path

_PATH = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "unifi_room_presence"
    / "settings.py"
)
_SPEC = importlib.util.spec_from_file_location("settings", _PATH)
settings = importlib.util.module_from_spec(_SPEC)
sys.modules["settings"] = settings
_SPEC.loader.exec_module(settings)


def test_defaults_are_the_macros_values():
    s = settings.parse_settings(None)
    assert (s.night_from, s.night_to) == (time(21), time(5))
    assert (s.gate_margin, s.gate_trap_after, s.loiter_hold) == (5, 600, 60)
    assert settings.parse_settings({"settings": None}) == s


def test_values_are_read():
    s = settings.parse_settings({"settings": {
        "night": {"from": "22:30:00", "to": "06:00:00"},
        "gate_margin": 8, "gate_trap_after": "300", "loiter_hold": 90.5,
    }})
    assert (s.night_from, s.night_to) == (time(22, 30), time(6))
    assert (s.gate_margin, s.gate_trap_after, s.loiter_hold) == (8, 300, 90.5)


def test_night_wraps_midnight():
    s = settings.Settings()
    assert s.is_night(time(21)) and s.is_night(time(23, 59)) and s.is_night(time(0))
    assert s.is_night(time(4, 59))
    assert not s.is_night(time(5)) and not s.is_night(time(12)) and not s.is_night(time(20, 59))


def test_night_within_a_day():
    s = settings.Settings(night_from=time(1), night_to=time(4))
    assert s.is_night(time(2)) and not s.is_night(time(4)) and not s.is_night(time(0))


def test_bad_values_warn_and_use_the_default():
    messages = []
    s = settings.parse_settings({"settings": {
        "night": {"from": "late"}, "gate_margin": "x", "loiter_hold": -3, "colour": 1,
    }}, messages.append)
    assert s == settings.Settings()
    assert len(messages) == 4


# ----------------------------------------------------------- schema_version


def _block(version=None, **extra):
    inner = dict(extra)
    if version is not None:
        inner["schema_version"] = version
    return {"settings": inner}


def _warned():
    log = []
    return log, log.append


def test_schema_version_missing_is_one_and_silent_while_the_schema_is_one():
    log, say = _warned()
    for block in (None, {}, {"settings": None}, {"settings": {}}, _block(night={})):
        assert settings.schema_version(block, say) == 1
    assert log == []


def test_schema_version_missing_warns_once_the_schema_is_newer():
    log, say = _warned()
    assert settings.schema_version({}, say, current=2) == 1
    assert len(log) == 1 and "not set" in log[0] and "version 2" in log[0]


def test_schema_version_is_read_and_the_same_version_is_quiet():
    log, say = _warned()
    assert settings.schema_version(_block(1), say) == 1
    assert settings.schema_version(_block(2), say, current=2) == 2
    assert log == []


def test_schema_version_that_is_not_a_whole_number_fails():
    import pytest

    for bad in ("one", "1", 1.5, 0, -1, True, [], {}):
        with pytest.raises(settings.SchemaVersionError):
            settings.schema_version(_block(bad))


def test_schema_version_newer_than_the_integration_fails_loudly():
    import pytest

    with pytest.raises(settings.SchemaVersionError) as err:
        settings.schema_version(_block(2))
    assert "newer" in str(err.value) and "update the integration" in str(err.value)


def test_schema_version_older_warns_and_is_migrated_up():
    log, say = _warned()
    steps = {
        1: lambda b: {**b, "step1": True},
        2: lambda b: {**b, "step2": True},
    }
    out = settings.migrate(_block(1, loiter_hold=30), say, current=3, migrations=steps)
    assert out["step1"] and out["step2"]
    assert out["settings"]["loiter_hold"] == 30
    assert len(log) == 1 and "older" in log[0]
    # A copy: the original is untouched.
    original = _block(1)
    settings.migrate(original, None, current=2, migrations={1: lambda b: {**b, "x": 1}})
    assert "x" not in original


def test_migrate_with_the_current_version_changes_nothing_and_none_stays_none():
    block = _block(1, gate_margin=2)
    assert settings.migrate(block) == block
    assert settings.migrate(None) is None
    assert settings.MIGRATIONS == {}  # no breaking change yet


def test_schema_version_is_not_an_unknown_setting_and_does_not_change_the_values():
    log, say = _warned()
    parsed = settings.parse_settings(_block(1, loiter_hold=30), say)
    assert parsed.loiter_hold == 30 and log == []


def test_min_confidence_defaults_to_zero_and_is_read():
    assert settings.parse_settings(None).min_confidence == 0
    assert settings.parse_settings({"settings": {"min_confidence": 30}}).min_confidence == 30
    assert settings.parse_settings({"settings": {"min_confidence": 45.4}}).min_confidence == 45
    assert settings.parse_settings({"settings": {"min_confidence": 100}}).min_confidence == 100


def test_a_bad_min_confidence_warns_and_uses_zero():
    for bad in (-1, 101, "high", True, None, [30]):
        log, say = _warned()
        assert settings.parse_settings({"settings": {"min_confidence": bad}}, say).min_confidence == 0
        assert len(log) == 1 and "min_confidence" in log[0]


def test_auto_enable_expiry_days_defaults_to_seven_and_is_read():
    assert settings.parse_settings(None).auto_enable_expiry_days == 7
    assert settings.parse_settings({"settings": {"auto_enable_expiry_days": 0}}).auto_enable_expiry_days == 0
    assert settings.parse_settings({"settings": {"auto_enable_expiry_days": 30}}).auto_enable_expiry_days == 30


def test_a_bad_auto_enable_expiry_days_warns_and_uses_seven():
    for bad in (-1, 1.5, "7", True, None):
        log, say = _warned()
        assert settings.parse_settings({"settings": {"auto_enable_expiry_days": bad}}, say).auto_enable_expiry_days == 7
        assert len(log) == 1 and "auto_enable_expiry_days" in log[0]
