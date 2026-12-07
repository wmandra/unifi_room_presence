"""Radio rules: where a connection on a given band puts someone.

Pure helpers, no Home Assistant imports. The optional block looks like:

    unifi_room_presence:
      radio:
        on_2_4ghz:
          default: outside
          access_points:
            - kitchen: back yard
              must_be_on: true
            - dining room: front porch

A band without a block is skipped. Within a band, an entry applies when the
access point the client is on is in the named area (the key); the value is the
room it gives. With ``must_be_on`` the room is used only while its room sensor
is on. Anything else on that band gets ``default``, if there is one.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

CONF_RADIO = "radio"
CONF_DEFAULT = "default"
CONF_ACCESS_POINTS = "access_points"
CONF_MUST_BE_ON = "must_be_on"

# The controller's name for a radio, and the key of its block.
BAND_KEYS = {"ng": "on_2_4ghz", "na": "on_5ghz", "6e": "on_6ghz"}


@dataclass(frozen=True)
class ApRule:
    """One access point entry."""

    area: str
    room: str
    must_be_on: bool = False


@dataclass(frozen=True)
class BandRule:
    """The rules of one band."""

    default: str | None
    access_points: tuple[ApRule, ...] = ()


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("true", "yes", "on", "1")
    return bool(value)


def parse_radio(
    block: Mapping[str, Any] | None,
    warn: Callable[[str], None] | None = None,
) -> dict[str, BandRule]:
    """Return the rules of each configured band, keyed by ``on_...ghz``."""
    say = warn or (lambda message: None)
    rules: dict[str, BandRule] = {}
    for band, raw in ((block or {}).get(CONF_RADIO) or {}).items():
        if band not in BAND_KEYS.values():
            say(f"radio: unknown band {band!r} ignored")
            continue
        raw = raw or {}
        default = raw.get(CONF_DEFAULT)
        default = str(default).strip() if default is not None else None
        entries: list[ApRule] = []
        for item in raw.get(CONF_ACCESS_POINTS) or []:
            if not isinstance(item, Mapping):
                say(f"radio {band}: access point entry {item!r} ignored")
                continue
            item = dict(item)
            must_be_on = _truthy(item.pop(CONF_MUST_BE_ON, False))
            if len(item) != 1:
                say(f"radio {band}: entry needs one 'area: room' pair, got {item!r}")
                continue
            ((area, room),) = item.items()
            area, room = str(area).strip(), str(room).strip()
            if not area or not room:
                say(f"radio {band}: entry with an empty area or room ignored")
                continue
            entries.append(ApRule(area, room, must_be_on))
        rules[band] = BandRule(default or None, tuple(entries))
    return rules


def radio_room(
    rules: Mapping[str, BandRule],
    radio: str | None,
    ap_area: str | None,
    *,
    canonical: Callable[[str], str | None],
    sensor_on: Callable[[str], bool],
) -> str | None:
    """Return the room for a connection, or None if the step does not apply.

    ``canonical`` returns the Home Assistant area name for a name, or None if
    there is no such area: entries naming a missing area are ignored.
    ``sensor_on`` says whether a room's presence sensor is on.
    """
    rule = rules.get(BAND_KEYS.get(radio or "", ""))
    if rule is None:
        return None
    here = canonical(ap_area) if ap_area else None
    for entry in rule.access_points:
        area, room = canonical(entry.area), canonical(entry.room)
        if area is None or room is None or area != here:
            continue
        if entry.must_be_on and not sensor_on(room):
            return rule.default
        return room
    return rule.default
