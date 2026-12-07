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
