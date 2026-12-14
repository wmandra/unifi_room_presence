"""Global settings from the ``settings:`` block. Pure, no Home Assistant imports.

    unifi_room_presence:
      settings:
        night: {from: "21:00:00", to: "05:00:00"}
        gate_margin: 5
        gate_trap_after: 600
        loiter_hold: 60
        stale_update_after: 90
        stale_signal_after: 300
        stale_ap_after: 0
        stale_night_factor: 4
        max_stale_signal: 0
        throttle_steps:
          - {after: 60, every: 30}
          - {after: 300, every: 120}
          - {after: 900, every: 600}
        throttle_max: 300
        throttle_power_save_factor: 2
        throttle_signal_delta: 3
        guests_hold_rooms: true
        hold_own_bedroom: false
        auto_enable_expiry_days: 7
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
CONF_MIN_CONFIDENCE = "min_confidence"
CONF_STALE_UPDATE_AFTER = "stale_update_after"
CONF_STALE_SIGNAL_AFTER = "stale_signal_after"
CONF_STALE_AP_AFTER = "stale_ap_after"
CONF_STALE_NIGHT_FACTOR = "stale_night_factor"
CONF_MAX_STALE_SIGNAL = "max_stale_signal"
CONF_THROTTLE_STEPS = "throttle_steps"
CONF_THROTTLE_MAX = "throttle_max"
CONF_THROTTLE_POWER_SAVE_FACTOR = "throttle_power_save_factor"
CONF_THROTTLE_SIGNAL_DELTA = "throttle_signal_delta"
CONF_LOG_MANUAL_SIGHTINGS = "log_manual_sightings"
CONF_GUESTS_HOLD_ROOMS = "guests_hold_rooms"
CONF_HOLD_OWN_BEDROOM = "hold_own_bedroom"
CONF_AUTO_ENABLE_EXPIRY_DAYS = "auto_enable_expiry_days"
CONF_SCHEMA_VERSION = "schema_version"

# The version of the YAML format this integration reads. Only a breaking
# change to the format raises it; new optional keys do not. When it is raised,
# add a function to MIGRATIONS that rewrites a version N block into N + 1.
SCHEMA_VERSION = 1

DEFAULT_NIGHT_FROM = time(21, 0, 0)
DEFAULT_NIGHT_TO = time(5, 0, 0)

# The finder runs less often for a client whose signal, access point and radio
# have not changed: (after, every) in seconds, see throttle.py.
DEFAULT_THROTTLE_STEPS: tuple[tuple[float, float], ...] = ((60.0, 30.0), (300.0, 120.0), (900.0, 600.0))


@dataclass(frozen=True)
class Settings:
    """Global settings; the defaults are the macro's values."""

    night_from: time = DEFAULT_NIGHT_FROM
    night_to: time = DEFAULT_NIGHT_TO
    gate_margin: float = 5.0
    gate_trap_after: float = 600.0
    loiter_hold: float = 60.0
    min_confidence: int = 0
    # Staleness, in seconds; 0 turns a check off (see staleness.py).
    stale_update_after: float = 90.0
    stale_signal_after: float = 300.0
    stale_ap_after: float = 0.0
    stale_night_factor: float = 4.0
    max_stale_signal: float = 0.0
    # Throttle (throttle.py). No steps turns it off; a max of 0 is no cap.
    throttle_steps: tuple[tuple[float, float], ...] = DEFAULT_THROTTLE_STEPS
    throttle_max: float = 300.0
    throttle_power_save_factor: float = 2.0
    throttle_signal_delta: float = 3.0
    # Log every manual sighting next to what the room finder alone answered.
    log_manual_sightings: bool = False
    # Single occupancy: guest devices count as occupants too (they can hold a
    # room against a person, and a person against them), see finder.py.
    guests_hold_rooms: bool = True
    # A person who has not moved keeps their own bedroom, when it is gated, instead
    # of another room of the pool with a sensor that is on (step 9), see finder.py.
    hold_own_bedroom: bool = False
    # Days unseen before a guest tracker on an auto-enabled SSID is removed (the
    # SSIDs are an option of the integration); 0 keeps them, see hub.py.
    auto_enable_expiry_days: int = 7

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


def _days(
    raw: Mapping[str, Any], key: str, default: int, say: Callable[[str], None]
) -> int:
    if key not in raw:
        return default
    value = raw[key]
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        say(f"settings: {key} {value!r} is not a whole number of days, using {default}")
        return default
    return value


def _factor(
    raw: Mapping[str, Any], key: str, default: float, say: Callable[[str], None]
) -> float:
    if key not in raw:
        return default
    value = raw[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 1:
        say(f"settings: {key} {value!r} is not a number of 1 or more, using {default:g}")
        return default
    return float(value)


def _steps(
    raw: Mapping[str, Any], key: str, default: tuple[tuple[float, float], ...],
    say: Callable[[str], None],
) -> tuple[tuple[float, float], ...]:
    """Read ``[{after: seconds, every: seconds}, ...]``, sorted by ``after``."""
    if key not in raw:
        return default
    value = raw[key]
    if value is None or value is False or value == []:
        return ()
    if not isinstance(value, list):
        say(f"settings: {key} {value!r} is not a list, using the default")
        return default
    steps: list[tuple[float, float]] = []
    for item in value:
        try:
            after, every = float(item["after"]), float(item["every"])
        except (TypeError, KeyError, ValueError):
            say(f"settings: {key} entry {item!r} needs after and every in seconds, ignored")
            continue
        if after < 0 or every <= 0:
            say(f"settings: {key} entry {item!r} needs after 0 or more and every above 0, ignored")
            continue
        steps.append((after, every))
    return tuple(sorted(steps))


def _flag(
    raw: Mapping[str, Any], key: str, default: bool, say: Callable[[str], None]
) -> bool:
    if key not in raw:
        return default
    value = raw[key]
    if not isinstance(value, bool):
        say(f"settings: {key} {value!r} is not true or false, using {str(default).lower()}")
        return default
    return value


def _percent(
    raw: Mapping[str, Any], key: str, default: int, say: Callable[[str], None]
) -> int:
    if key not in raw:
        return default
    value = raw[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100:
        say(f"settings: {key} {value!r} is not a number from 0 to 100, using {default}")
        return default
    return round(value)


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
        CONF_NIGHT, CONF_GATE_MARGIN, CONF_GATE_TRAP_AFTER, CONF_LOITER_HOLD,
        CONF_MIN_CONFIDENCE, CONF_SCHEMA_VERSION, CONF_STALE_UPDATE_AFTER,
        CONF_STALE_SIGNAL_AFTER, CONF_STALE_AP_AFTER, CONF_STALE_NIGHT_FACTOR,
        CONF_MAX_STALE_SIGNAL, CONF_LOG_MANUAL_SIGHTINGS, CONF_THROTTLE_STEPS,
        CONF_THROTTLE_MAX, CONF_THROTTLE_POWER_SAVE_FACTOR, CONF_THROTTLE_SIGNAL_DELTA,
        CONF_GUESTS_HOLD_ROOMS, CONF_HOLD_OWN_BEDROOM, CONF_AUTO_ENABLE_EXPIRY_DAYS,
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
        min_confidence=_percent(raw, CONF_MIN_CONFIDENCE, 0, say),
        stale_update_after=_seconds(raw, CONF_STALE_UPDATE_AFTER, 90.0, say),
        stale_signal_after=_seconds(raw, CONF_STALE_SIGNAL_AFTER, 300.0, say),
        stale_ap_after=_seconds(raw, CONF_STALE_AP_AFTER, 0.0, say),
        stale_night_factor=_factor(raw, CONF_STALE_NIGHT_FACTOR, 4.0, say),
        max_stale_signal=_seconds(raw, CONF_MAX_STALE_SIGNAL, 0.0, say),
        throttle_steps=_steps(raw, CONF_THROTTLE_STEPS, DEFAULT_THROTTLE_STEPS, say),
        throttle_max=_seconds(raw, CONF_THROTTLE_MAX, 300.0, say),
        throttle_power_save_factor=_factor(raw, CONF_THROTTLE_POWER_SAVE_FACTOR, 2.0, say),
        throttle_signal_delta=_seconds(raw, CONF_THROTTLE_SIGNAL_DELTA, 3.0, say),
        log_manual_sightings=_flag(raw, CONF_LOG_MANUAL_SIGHTINGS, False, say),
        guests_hold_rooms=_flag(raw, CONF_GUESTS_HOLD_ROOMS, True, say),
        hold_own_bedroom=_flag(raw, CONF_HOLD_OWN_BEDROOM, False, say),
        auto_enable_expiry_days=_days(raw, CONF_AUTO_ENABLE_EXPIRY_DAYS, 7, say),
    )


class SchemaVersionError(ValueError):
    """The configuration's schema_version cannot be used: the load must fail."""


# Version N -> a function that returns the block rewritten for version N + 1.
# Empty until the first breaking change to the format.
MIGRATIONS: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {}


def schema_version(
    block: Mapping[str, Any] | None,
    warn: Callable[[str], None] | None = None,
    *,
    current: int | None = None,
) -> int:
    """Return the schema version of a configuration block, or raise.

    A missing ``settings: schema_version`` is read as version 1; it warns only
    when the integration's schema is already newer than 1, since only then is
    the file out of date. Anything that is not a whole number of 1 or more
    raises ``SchemaVersionError``, and so does a version newer than this
    integration knows. An older version is accepted (migrate it with
    ``migrate``).
    """
    say = warn or (lambda message: None)
    current = SCHEMA_VERSION if current is None else current
    raw = (block or {}).get(CONF_SETTINGS)
    if raw is None or not isinstance(raw, Mapping) or CONF_SCHEMA_VERSION not in raw:
        if current > 1:
            say(
                f"settings: schema_version is not set, reading the configuration "
                f"as version 1; this integration reads version {current}"
            )
        return 1
    value = raw[CONF_SCHEMA_VERSION]
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise SchemaVersionError(
            f"settings: schema_version {value!r} must be a whole number, 1 or more"
        )
    if value > current:
        raise SchemaVersionError(
            f"settings: schema_version {value} is newer than this integration "
            f"reads (version {current}); update the integration or lower schema_version"
        )
    if value < current:
        say(
            f"settings: schema_version {value} is older than the current {current}; "
            f"reading the configuration as version {value} and migrating it"
        )
    return value


def migrate(
    block: Mapping[str, Any] | None,
    warn: Callable[[str], None] | None = None,
    *,
    current: int | None = None,
    migrations: Mapping[int, Callable[[dict[str, Any]], dict[str, Any]]] | None = None,
) -> dict[str, Any] | None:
    """Return the block rewritten for the current schema (a copy; same if current)."""
    if block is None:
        return None
    current = SCHEMA_VERSION if current is None else current
    steps = MIGRATIONS if migrations is None else migrations
    version = schema_version(block, warn, current=current)
    result = dict(block)
    while version < current:
        result = steps[version](result)
        version += 1
    return result
