"""Radio rules: where a connection on a given band puts someone.

Pure helpers, no Home Assistant imports. The optional block looks like:

    unifi_room_presence:
      radio:
        on_2_4ghz:
          default: outside
          overrides:
            - kitchen: back yard
              must_be_on: false
            - dining room: front porch
        on_6ghz:
          overrides:
            - master bedroom: master bedroom
              min_signal: -65

A band without a block is skipped. Within a band, an entry applies when the
access point the client is on is in the named area (the key); the value is the
room it gives. The room is used only while its occupancy sensor is on when the
room has ``must_be_on`` (in the ``rooms:`` block), unless the entry sets
``must_be_on`` itself: ``true`` forces the test, ``false`` skips it. An entry with ``min_signal``
applies only while the client's signal is at least that strong (-65 means -65
dBm or stronger); without a signal, or weaker, the entry is skipped and the
next one is tried. Anything else on that band gets ``default``, if there is one.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

CONF_RADIO = "radio"
CONF_DEFAULT = "default"
CONF_OVERRIDES = "overrides"
CONF_MUST_BE_ON = "must_be_on"
CONF_MIN_SIGNAL = "min_signal"

# The controller's name for a radio, and the key of its block.
BAND_KEYS = {"ng": "on_2_4ghz", "na": "on_5ghz", "6e": "on_6ghz"}


@dataclass(frozen=True)
class ApRule:
    """One override."""

    area: str
    room: str
    must_be_on: bool | None = None  # None: the room's own setting
    min_signal: float | None = None  # None: any signal


@dataclass(frozen=True)
class BandRule:
    """The rules of one band."""

    default: str | None
    overrides: tuple[ApRule, ...] = ()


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
        for item in raw.get(CONF_OVERRIDES) or []:
            if not isinstance(item, Mapping):
                say(f"radio {band}: override {item!r} ignored")
                continue
            item = dict(item)
            must_be_on = (
                _truthy(item.pop(CONF_MUST_BE_ON)) if CONF_MUST_BE_ON in item else None
            )
            min_signal = None
            if CONF_MIN_SIGNAL in item:
                raw_signal = item.pop(CONF_MIN_SIGNAL)
                try:
                    min_signal = float(raw_signal)
                except (TypeError, ValueError):
                    say(f"radio {band}: min_signal {raw_signal!r} is not a number, entry ignored")
                    continue
            if len(item) != 1:
                say(f"radio {band}: entry needs one 'area: room' pair, got {item!r}")
                continue
            ((area, room),) = item.items()
            area, room = str(area).strip(), str(room).strip()
            if not area or not room:
                say(f"radio {band}: entry with an empty area or room ignored")
                continue
            entries.append(ApRule(area, room, must_be_on, min_signal))
        rules[band] = BandRule(default or None, tuple(entries))
    return rules


def radio_room(
    rules: Mapping[str, BandRule],
    radio: str | None,
    ap_area: str | None,
    *,
    signal: float | None = None,
    canonical: Callable[[str], str | None],
    sensor_on: Callable[[str], bool],
    room_must_be_on: Callable[[str], bool] = lambda room: False,
) -> str | None:
    """Return the room for a connection, or None if the step does not apply.

    ``signal`` is the client's signal in dBm, None if unknown: an entry with
    ``min_signal`` is skipped without one.
    ``canonical`` returns the Home Assistant area name for a name, or None if
    there is no such area: entries naming a missing area are ignored.
    ``sensor_on`` says whether a room's occupancy sensor is on, and
    ``room_must_be_on`` whether the room is configured with ``must_be_on``.
    """
    rule = rules.get(BAND_KEYS.get(radio or "", ""))
    if rule is None:
        return None
    here = canonical(ap_area) if ap_area else None
    for entry in rule.overrides:
        area, room = canonical(entry.area), canonical(entry.room)
        if area is None or room is None or area != here:
            continue
        if entry.min_signal is not None and (signal is None or signal < entry.min_signal):
            continue
        wanted = room_must_be_on(room) if entry.must_be_on is None else entry.must_be_on
        if wanted and not sensor_on(room):
            return rule.default
        return room
    return rule.default
