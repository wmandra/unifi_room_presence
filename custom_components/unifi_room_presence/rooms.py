"""Room options from the ``rooms:`` block. Pure, no Home Assistant imports.

    unifi_room_presence:
      rooms:
        basement:
          occupancy_sensor: binary_sensor.room_presence_basement
          must_be_on: true
          loiter: true
          gated_by: [stairs]
          hints:
            - {entity: binary_sensor.room_presence_basement, state: "on"}

Room names are free text and compared without regard to case. Every option is
optional. Most are read but not used yet; see the plan for the order they are
built in.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

CONF_ROOMS = "rooms"
CONF_OCCUPANCY_SENSOR = "occupancy_sensor"
CONF_MUST_BE_ON = "must_be_on"
CONF_LOITER = "loiter"
CONF_SINGLE_OCCUPANCY = "single_occupancy"
CONF_AP_PRIORITY = "ap_priority"
CONF_PRIMARY = "primary"
CONF_SECONDARY = "secondary"
CONF_GATED_BY = "gated_by"
CONF_ROOM = "room"
CONF_MARGIN = "margin"
CONF_TRAP_AFTER = "trap_after"
CONF_SPECIAL_PURPOSE = "special_purpose"
CONF_ACTIVE_WHEN = "active_when"
CONF_GATHERS_IN = "gathers_in"
CONF_GATHERS_FROM = "gathers_from"
CONF_HINTS = "hints"
CONF_ACTIVITY_ATTRIBUTE = "activity_attribute"
CONF_ENTITY = "entity"
CONF_STATE = "state"

_OPTIONS = {
    CONF_OCCUPANCY_SENSOR, CONF_MUST_BE_ON, CONF_LOITER, CONF_SINGLE_OCCUPANCY,
    CONF_AP_PRIORITY, CONF_GATED_BY, CONF_SPECIAL_PURPOSE, CONF_HINTS, CONF_ACTIVITY_ATTRIBUTE,
    "sightings",  # read by sightings.py
}
_ENTITY_ID = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+$")


@dataclass(frozen=True)
class Gate:
    """A room that has to be occupied to enter or leave another."""

    room: str
    margin: float | None = None      # None: the global gate_margin
    trap_after: float | None = None  # None: the global gate_trap_after


@dataclass(frozen=True)
class Hint:
    """Hard evidence for a room: ``entity`` is in ``state``."""

    entity: str
    state: str


@dataclass(frozen=True)
class SpecialPurpose:
    """A room that only counts while ``active_when`` is on."""

    active_when: str
    gathers_in: str | None = None
    gathers_from: tuple[str, ...] = ()


@dataclass(frozen=True)
class RoomConfig:
    """The options of one room."""

    name: str
    occupancy_sensor: str | None = None
    must_be_on: bool = False
    loiter: bool = False
    single_occupancy: bool = False
    ap_primary: tuple[str, ...] = ()
    ap_secondary: tuple[str, ...] = ()
    gated_by: tuple[Gate, ...] = ()
    special_purpose: SpecialPurpose | None = None
    hints: tuple[Hint, ...] = ()
    # The attribute of the occupancy sensor that holds what is going on in the room
    # (for example ``current_activity``); the Room device gets an Activity sensor.
    activity_attribute: str | None = None


def activity_value(attributes: Mapping[str, Any] | None, name: str | None) -> str | None:
    """Return the room's activity: the value of attribute ``name``, or None.

    None (shown as unknown) when no attribute is configured, the sensor is
    missing, the attribute is missing, or its value is empty.
    """
    if not name or not attributes:
        return None
    value = attributes.get(name)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


@dataclass(frozen=True)
class RoomsConfig:
    """All configured rooms, looked up by name without regard to case."""

    rooms: Mapping[str, RoomConfig]

    def get(self, name: str | None) -> RoomConfig | None:
        """Return the options of a room, or None if it is not configured."""
        return self.rooms.get(name.strip().casefold()) if name else None

    def __iter__(self) -> Iterator[RoomConfig]:
        return iter(self.rooms.values())

    def __bool__(self) -> bool:
        return bool(self.rooms)

    @property
    def entities(self) -> frozenset[str]:
        """Return every entity the room finder reads: sensors, hints, switches."""
        found = set(self.sensors)
        for room in self:
            found.update(hint.entity for hint in room.hints)
            if room.special_purpose:
                found.add(room.special_purpose.active_when)
        return frozenset(found)

    @property
    def sensors(self) -> frozenset[str]:
        """Return the entity IDs of all occupancy sensors."""
        return frozenset(r.occupancy_sensor for r in self if r.occupancy_sensor)


def state_text(value: Any) -> str:
    """Return a state for comparison; YAML turns an unquoted on into True."""
    if isinstance(value, bool):
        return "on" if value else "off"
    return str(value).strip().casefold()


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("true", "yes", "on", "1")
    return bool(value)


def _names(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        value = [value]
    return tuple(str(v).strip() for v in value if str(v).strip())


def _entity(value: Any, where: str, say: Callable[[str], None]) -> str | None:
    text = str(value).strip().lower() if value is not None else ""
    if not _ENTITY_ID.match(text):
        say(f"rooms {where}: {value!r} is not an entity ID, ignored")
        return None
    return text


def _seconds(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def _gates(name: str, items: Any, say: Callable[[str], None]) -> tuple[Gate, ...]:
    if isinstance(items, (str, Mapping)):
        items = [items]
    gates: list[Gate] = []
    for item in items or []:
        if isinstance(item, Mapping):
            room = str(item.get(CONF_ROOM) or "").strip()
            margin = _seconds(item[CONF_MARGIN]) if CONF_MARGIN in item else None
            trap = _seconds(item[CONF_TRAP_AFTER]) if CONF_TRAP_AFTER in item else None
            if set(item) - {CONF_ROOM, CONF_MARGIN, CONF_TRAP_AFTER} or (
                CONF_MARGIN in item and margin is None
            ) or (CONF_TRAP_AFTER in item and trap is None):
                say(f"rooms {name}: gated_by entry {item!r} has a bad option, ignored")
                continue
        else:
            room, margin, trap = str(item).strip(), None, None
        if not room:
            say(f"rooms {name}: gated_by entry {item!r} has no room, ignored")
            continue
        gates.append(Gate(room, margin, trap))
    return tuple(gates)


def _hints(name: str, items: Any, say: Callable[[str], None]) -> tuple[Hint, ...]:
    hints: list[Hint] = []
    for item in items or []:
        if (
            not isinstance(item, Mapping)
            or set(item) - {CONF_ENTITY, CONF_STATE}
            or CONF_STATE not in item
        ):
            say(f"rooms {name}: hint {item!r} needs entity and state, ignored")
            continue
        entity = _entity(item.get(CONF_ENTITY), f"{name} hint", say)
        if entity:
            hints.append(Hint(entity, state_text(item[CONF_STATE])))
    return tuple(hints)


def _special(name: str, raw: Any, say: Callable[[str], None]) -> SpecialPurpose | None:
    if not isinstance(raw, Mapping) or set(raw) - {CONF_ACTIVE_WHEN, CONF_GATHERS_IN, CONF_GATHERS_FROM}:
        say(f"rooms {name}: special_purpose {raw!r} ignored")
        return None
    entity = _entity(raw.get(CONF_ACTIVE_WHEN), f"{name} active_when", say)
    if entity is None:
        return None
    gathers = str(raw.get(CONF_GATHERS_IN) or "").strip() or None
    return SpecialPurpose(entity, gathers, _names(raw.get(CONF_GATHERS_FROM)))


def parse_rooms(
    block: Mapping[str, Any] | None,
    warn: Callable[[str], None] | None = None,
) -> RoomsConfig:
    """Return the configured rooms."""
    say = warn or (lambda message: None)
    rooms: dict[str, RoomConfig] = {}
    for raw_name, raw in ((block or {}).get(CONF_ROOMS) or {}).items():
        name = str(raw_name).strip()
        raw = raw or {}
        if not name or not isinstance(raw, Mapping):
            say(f"rooms: entry {raw_name!r} ignored")
            continue
        if name.casefold() in rooms:
            say(f"rooms: {name!r} is listed twice, the later entry is used")
        for key in set(raw) - _OPTIONS:
            say(f"rooms {name}: unknown option {key!r} ignored")
        sensor = None
        if raw.get(CONF_OCCUPANCY_SENSOR) is not None:
            sensor = _entity(raw[CONF_OCCUPANCY_SENSOR], f"{name} occupancy_sensor", say)
        priority = raw.get(CONF_AP_PRIORITY) or {}
        if not isinstance(priority, Mapping) or set(priority) - {CONF_PRIMARY, CONF_SECONDARY}:
            say(f"rooms {name}: ap_priority {priority!r} ignored")
            priority = {}
        activity = None
        if raw.get(CONF_ACTIVITY_ATTRIBUTE) is not None:
            activity = str(raw[CONF_ACTIVITY_ATTRIBUTE]).strip() or None
            if activity is None:
                say(f"rooms {name}: activity_attribute is empty, ignored")
            elif sensor is None:
                say(f"rooms {name}: activity_attribute needs an occupancy_sensor, ignored")
                activity = None
        rooms[name.casefold()] = RoomConfig(
            name=name,
            occupancy_sensor=sensor,
            must_be_on=_truthy(raw.get(CONF_MUST_BE_ON, False)),
            loiter=_truthy(raw.get(CONF_LOITER, False)),
            single_occupancy=_truthy(raw.get(CONF_SINGLE_OCCUPANCY, False)),
            ap_primary=_names(priority.get(CONF_PRIMARY)),
            ap_secondary=_names(priority.get(CONF_SECONDARY)),
            gated_by=_gates(name, raw.get(CONF_GATED_BY), say),
            special_purpose=(
                _special(name, raw[CONF_SPECIAL_PURPOSE], say)
                if raw.get(CONF_SPECIAL_PURPOSE) is not None else None
            ),
            hints=_hints(name, raw.get(CONF_HINTS), say),
            activity_attribute=activity,
        )
    return RoomsConfig(rooms)
