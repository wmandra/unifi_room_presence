"""Global settings from the ``settings:`` block. Pure, no Home Assistant imports.

    unifi_room_presence:
      settings:
        night: {from: "21:00:00", to: "05:00:00"}
        gate_margin: 5
        gate_trap_after: 600
        loiter_hold: 60
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import time
from typing import Any

CONF_SETTINGS = "settings"
CONF_NIGHT = "night"
CONF_FROM = "from"
CONF_TO = "to"
CONF_GATE_MARGIN = "gate_margin"
CONF_GATE_TRAP_AFTER = "gate_trap_after"
CONF_LOITER_HOLD = "loiter_hold"

DEFAULT_NIGHT_FROM = time(21, 0, 0)
DEFAULT_NIGHT_TO = time(5, 0, 0)


@dataclass(frozen=True)
class Settings:
    """Global settings; the defaults are the macro's values."""

    night_from: time = DEFAULT_NIGHT_FROM
    night_to: time = DEFAULT_NIGHT_TO
    gate_margin: float = 5.0
    gate_trap_after: float = 600.0
    loiter_hold: float = 60.0

    def is_night(self, at: time) -> bool:
        """Return True if ``at`` is between the start and end of night."""
        if self.night_from <= self.night_to:
            return self.night_from <= at < self.night_to
        return at >= self.night_from or at < self.night_to


def _seconds(
    raw: Mapping[str, Any], key: str, default: float, say: Callable[[str], None]
) -> float:
    if key not in raw:
        return default
    try:
        value = float(raw[key])
    except (TypeError, ValueError):
        value = -1.0
    if value < 0:
        say(f"settings: {key} {raw[key]!r} is not a number of seconds, using {default:g}")
        return default
    return value


def _clock(value: Any, default: time, key: str, say: Callable[[str], None]) -> time:
    if value is None:
        return default
    try:
        return time.fromisoformat(str(value).strip())
    except ValueError:
        say(f"settings: night {key} {value!r} is not a time (HH:MM:SS), using {default}")
        return default


def parse_settings(
    block: Mapping[str, Any] | None,
    warn: Callable[[str], None] | None = None,
) -> Settings:
    """Return the settings, with the defaults for anything missing or bad."""
    say = warn or (lambda message: None)
    raw = (block or {}).get(CONF_SETTINGS) or {}
    if not isinstance(raw, Mapping):
        say(f"settings: {raw!r} ignored")
        return Settings()
    for key in set(raw) - {
        CONF_NIGHT, CONF_GATE_MARGIN, CONF_GATE_TRAP_AFTER, CONF_LOITER_HOLD
    }:
        say(f"settings: unknown option {key!r} ignored")
    night = raw.get(CONF_NIGHT) or {}
    if not isinstance(night, Mapping):
        say(f"settings: night {night!r} ignored")
        night = {}
    return Settings(
        night_from=_clock(night.get(CONF_FROM), DEFAULT_NIGHT_FROM, CONF_FROM, say),
        night_to=_clock(night.get(CONF_TO), DEFAULT_NIGHT_TO, CONF_TO, say),
        gate_margin=_seconds(raw, CONF_GATE_MARGIN, 5.0, say),
        gate_trap_after=_seconds(raw, CONF_GATE_TRAP_AFTER, 600.0, say),
        loiter_hold=_seconds(raw, CONF_LOITER_HOLD, 60.0, say),
    )
