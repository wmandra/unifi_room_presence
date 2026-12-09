"""Sightings of a person in a room (Face ID, a door tag, a manual fix, ...).

Pure helpers, no Home Assistant imports. A sighting says "this person was seen
in this room" and holds for a number of seconds. Every valid call to the action
is kept in a list per person until its hold runs out. Step 0 of the room
finder uses the best sighting that is at or above its threshold (highest
confidence, the newest on a tie); the hint step of the finder re-adds the rooms
of the others as candidates.

The ``sightings:`` block defines the sources::

    unifi_room_presence:
      sightings:
        - name: face
          type: sighting        # sighting | hint
          threshold: 60         # 1..99, default 1
          hold: 120             # seconds, default 60
          rooms: [front porch, foyer]
      rooms:
        foyer:
          sightings:
            face: {threshold: 40, hold: 60}   # per-room override

A call with a basis that is not defined is accepted as a ``sighting`` source
with a threshold of 50, a hold of 60 and no room restriction.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

CONF_SIGHTINGS = "sightings"
CONF_NAME = "name"
CONF_TYPE = "type"
CONF_THRESHOLD = "threshold"
CONF_HOLD = "hold"
CONF_ROOMS = "rooms"

TYPE_SIGHTING = "sighting"
TYPE_HINT = "hint"
TYPES = (TYPE_SIGHTING, TYPE_HINT)

BASIS_SIGHTING = "sighting"
BASIS_MANUAL = "manual"

CONFIDENCE_DEFAULT = 99   # when the call has none
CONFIDENCE_MAX = 99
CONFIDENCE_MANUAL = 100
THRESHOLD_DEFAULT = 1     # a configured source without a threshold
THRESHOLD_MAX = 99
THRESHOLD_UNCONFIGURED = 50
HOLD_DEFAULT = 60
HOLD_MIN = 1
HOLD_MAX = 3600

# The bases the room finder gives its own meaning; a source cannot use them.
FINDER_BASES = frozenset(
    {
        "sensor", "gate", "pruned", "single", "claim", "fallback", "context",
        "loiter", "no_match", "habit", "hints", "occupied", "night", "order", "stale",
        "radio",
    }
)
RESERVED_NAMES = FINDER_BASES | {BASIS_SIGHTING, BASIS_MANUAL}

_SLUG = re.compile(r"^[a-z0-9_]+$")
_SOURCE_KEYS = {CONF_NAME, CONF_TYPE, CONF_THRESHOLD, CONF_HOLD, CONF_ROOMS}
_OVERRIDE_KEYS = {CONF_THRESHOLD, CONF_HOLD}


class SightingConfigError(ValueError):
    """The sightings configuration is not valid; the integration fails to load."""


class SightingCallError(ValueError):
    """A call to the action is refused."""


def manual_sighting_line(
    person: str,
    mac: str,
    manual_room: str,
    found: Any,
    attributes: Mapping[str, Any],
    staleness: str,
) -> str:
    """One log line: a manual sighting next to what the room finder alone said.

    ``found`` is the finder's RoomResult computed without the sighting. The
    line is for tuning the signal bands: the person is really in
    ``manual_room``; the rest is what the finder saw.
    """
    agrees = (found.room or "").lower() == manual_room.lower()
    return (
        f"manual sighting: person={person} tracker={mac} room={manual_room} | "
        f"finder: room={found.room} basis={found.basis} confidence={found.confidence} "
        f"agrees={'yes' if agrees else 'no'} candidates={list(found.candidates)} | "
        f"ap={found.ap_name} ap_mac={found.ap_mac} signal={attributes.get('signal')} "
        f"radio={attributes.get('radio')} staleness={staleness}"
    )


def _key(name: object) -> str:
    return str(name).strip().casefold()


def _number(value: object, label: str, low: float, high: float, whole: bool) -> float:
    if isinstance(value, bool):
        raise SightingConfigError(f"{label} must be a number, not {value!r}")
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise SightingConfigError(f"{label} must be a number, not {value!r}") from None
    if whole and not number.is_integer():
        raise SightingConfigError(f"{label} must be a whole number, not {value!r}")
    if not low <= number <= high:
        raise SightingConfigError(f"{label} must be between {low:g} and {high:g}, not {value!r}")
    return int(number) if whole else number


@dataclass(frozen=True)
class Source:
    """A configured source of sightings."""

    name: str
    type: str
    threshold: int
    hold: float | None
    rooms: tuple[str, ...]


@dataclass(frozen=True)
class Override:
    """What a room changes for a source."""

    threshold: int | None = None
    hold: float | None = None


@dataclass(frozen=True)
class Resolved:
    """How a call is treated: the rules for its basis in its room."""

    basis: str
    type: str
    threshold: int
    hold: float
    manual: bool = False


@dataclass(frozen=True)
class Sighting:
    """One accepted call."""

    room: str
    basis: str
    confidence: int
    qualifies: bool     # at or above its threshold: it can decide step 0
    set_at: float
    expires_at: float


def _override(label: str, raw: object) -> Override:
    if raw is None:
        return Override()
    if not isinstance(raw, Mapping):
        raise SightingConfigError(f"{label} must be a mapping with threshold and/or hold")
    extra = set(raw) - _OVERRIDE_KEYS
    if extra:
        raise SightingConfigError(
            f"{label} can only set threshold and hold, not {sorted(map(str, extra))}"
        )
    threshold = hold = None
    if raw.get(CONF_THRESHOLD) is not None:
        threshold = _number(raw[CONF_THRESHOLD], f"{label} threshold", 1, THRESHOLD_MAX, True)
    if raw.get(CONF_HOLD) is not None:
        hold = _number(raw[CONF_HOLD], f"{label} hold", HOLD_MIN, HOLD_MAX, False)
    return Override(threshold, hold)


class SightingsConfig:
    """The configured sources and the per-room overrides."""

    def __init__(
        self,
        sources: Mapping[str, Source] | None = None,
        overrides: Mapping[tuple[str, str], Override] | None = None,
    ) -> None:
        self.sources: Mapping[str, Source] = dict(sources or {})
        self.overrides: Mapping[tuple[str, str], Override] = dict(overrides or {})

    def resolve(self, basis: str | None, room: str) -> Resolved:
        """Return the rules for a call, or raise SightingCallError."""
        name = _key(basis or BASIS_SIGHTING)
        room_key = _key(room)
        source = self.sources.get(name)
        if source is not None:
            if room_key not in {_key(r) for r in source.rooms}:
                raise SightingCallError(
                    f"The sighting source {name!r} is not set up for {room}; "
                    f"it is set up for {', '.join(source.rooms)}"
                )
            override = self.overrides.get((room_key, name), Override())
            threshold = override.threshold if override.threshold is not None else source.threshold
            hold = override.hold if override.hold is not None else source.hold
            return Resolved(
                name, source.type, threshold, HOLD_DEFAULT if hold is None else hold
            )
        if name == BASIS_MANUAL:
            return Resolved(name, TYPE_SIGHTING, 1, HOLD_DEFAULT, manual=True)
        if name in FINDER_BASES:
            raise SightingCallError(
                f"{name!r} is a basis the room finder uses itself; pick another name"
            )
        return Resolved(name, TYPE_SIGHTING, THRESHOLD_UNCONFIGURED, HOLD_DEFAULT)


def parse_sightings(block: Mapping[str, object] | None) -> SightingsConfig:
    """Return the sightings configuration of the ``unifi_room_presence`` block.

    Raises SightingConfigError for anything wrong, so that the integration
    fails to load instead of guessing.
    """
    block = block or {}
    raw_sources = block.get(CONF_SIGHTINGS)
    if raw_sources is None:
        raw_sources = []
    if not isinstance(raw_sources, list):
        raise SightingConfigError("sightings must be a list of sources")
    sources: dict[str, Source] = {}
    for index, raw in enumerate(raw_sources, 1):
        label = f"sightings entry {index}"
        if not isinstance(raw, Mapping):
            raise SightingConfigError(f"{label} must be a mapping")
        extra = set(raw) - _SOURCE_KEYS
        if extra:
            raise SightingConfigError(f"{label}: unknown option {sorted(map(str, extra))}")
        name = str(raw.get(CONF_NAME) or "").strip()
        if not name:
            raise SightingConfigError(f"{label} needs a name")
        label = f"sightings {name}"
        if not _SLUG.match(name):
            raise SightingConfigError(
                f"{label}: the name must be lowercase letters, digits and underscores"
            )
        if name in RESERVED_NAMES:
            raise SightingConfigError(
                f"{label}: {name!r} is a basis the room finder uses, pick another name"
            )
        if name in sources:
            raise SightingConfigError(f"{label}: the name is used twice")
        kind = raw.get(CONF_TYPE, TYPE_SIGHTING)
        if kind not in TYPES:
            raise SightingConfigError(f"{label}: type must be one of {', '.join(TYPES)}")
        threshold = THRESHOLD_DEFAULT
        if raw.get(CONF_THRESHOLD) is not None:
            threshold = _number(raw[CONF_THRESHOLD], f"{label} threshold", 1, THRESHOLD_MAX, True)
        hold = None
        if raw.get(CONF_HOLD) is not None:
            hold = _number(raw[CONF_HOLD], f"{label} hold", HOLD_MIN, HOLD_MAX, False)
        rooms = raw.get(CONF_ROOMS)
        if isinstance(rooms, str):
            rooms = [rooms]
        if not isinstance(rooms, list) or not rooms or not all(
            isinstance(r, str) and r.strip() for r in rooms
        ):
            raise SightingConfigError(f"{label} needs rooms: a list of room names")
        sources[name] = Source(name, kind, threshold, hold, tuple(r.strip() for r in rooms))

    overrides: dict[tuple[str, str], Override] = {}
    rooms_block = block.get("rooms") or {}
    if isinstance(rooms_block, Mapping):
        for room_name, room_raw in rooms_block.items():
            if not isinstance(room_raw, Mapping) or room_raw.get(CONF_SIGHTINGS) is None:
                continue
            per_room = room_raw[CONF_SIGHTINGS]
            label = f"rooms {room_name} sightings"
            if not isinstance(per_room, Mapping):
                raise SightingConfigError(f"{label} must map a source name to its overrides")
            for source_name, raw in per_room.items():
                name = _key(source_name)
                source = sources.get(name)
                if source is None:
                    raise SightingConfigError(f"{label}: {source_name!r} is not a source in sightings")
                if _key(room_name) not in {_key(r) for r in source.rooms}:
                    raise SightingConfigError(
                        f"{label}: {source_name!r} is not set up for this room in sightings"
                    )
                overrides[(_key(room_name), name)] = _override(f"{label} {source_name}", raw)
    return SightingsConfig(sources, overrides)


def accept(
    config: SightingsConfig,
    *,
    basis: str | None,
    room: str,
    confidence: float | None,
    hold: float | None,
    now: float,
) -> Sighting | None:
    """Return the sighting for a call, None if it is silently ignored.

    Raises SightingCallError when the basis cannot be used. ``room`` is the
    room as it is shown (an area name).
    """
    rules = config.resolve(basis, room)
    if rules.manual:
        value = CONFIDENCE_MANUAL
    else:
        value = round(CONFIDENCE_DEFAULT if confidence is None else confidence)
        if value <= 0:
            return None
        value = min(value, CONFIDENCE_MAX)
        if rules.type == TYPE_HINT and value < rules.threshold:
            return None
    qualifies = rules.manual or (rules.type == TYPE_SIGHTING and value >= rules.threshold)
    seconds = rules.hold if hold is None else hold
    return Sighting(room, rules.basis, value, qualifies, now, now + seconds)


class SightingStore:
    """The sightings of every person, in memory."""

    def __init__(self) -> None:
        self._items: dict[str, list[Sighting]] = {}

    def report(self, person: str, sighting: Sighting) -> None:
        """Keep a sighting until its hold runs out."""
        items = [s for s in self._items.get(person, []) if s.expires_at > sighting.set_at]
        items.append(sighting)
        self._items[person] = items

    def entries(self, person: str, now: float) -> list[Sighting]:
        """Return the sightings of the person that have not expired."""
        items = [s for s in self._items.get(person, []) if s.expires_at > now]
        if items:
            self._items[person] = items
        else:
            self._items.pop(person, None)
        return items

    def best(self, person: str, now: float) -> Sighting | None:
        """Return the sighting that decides step 0, or None.

        Only sightings at or above their threshold count. The highest
        confidence wins; the newest breaks a tie.
        """
        best: Sighting | None = None
        for item in self.entries(person, now):
            if not item.qualifies:
                continue
            if best is None or (item.confidence, item.set_at) >= (best.confidence, best.set_at):
                best = item
        return best

    def hint_rooms(self, person: str, now: float) -> list[str]:
        """Return the rooms of every sighting, ranked by confidence then newest."""
        ranked = sorted(
            self.entries(person, now), key=lambda s: (s.confidence, s.set_at), reverse=True
        )
        rooms: list[str] = []
        seen: set[str] = set()
        for item in ranked:
            if _key(item.room) not in seen:
                seen.add(_key(item.room))
                rooms.append(item.room)
        return rooms
