"""Coarse signal bands: which rooms a signal strength on an AP allows.

Pure helpers, no Home Assistant imports. The optional block looks like:

    unifi_room_presence:
      signal_bands:
        hallway:                       # the area of the access point
          - {min: -44, rooms: [hallway, bathroom, master bedroom]}
          - {min: -60, rooms: [front foyer, front porch]}
          - {rooms: [front porch, basement]}   # no min: anything weaker

Bands are checked strongest to weakest; the first whose ``min`` (dBm) the
signal meets wins. An entry without ``min`` catches everything. A missing
signal counts as 0 dBm, the strongest band, as the macro does. Room order is
kept. Room names are free text.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

CONF_SIGNAL_BANDS = "signal_bands"
CONF_MIN = "min"
CONF_ROOMS = "rooms"


@dataclass(frozen=True)
class Band:
    """One band: rooms allowed while the signal is at least ``min``."""

    min: float | None
    rooms: tuple[str, ...]


def _rooms(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        value = [value]
    return tuple(str(room).strip() for room in value if str(room).strip())


def parse_bands(
    block: Mapping[str, Any] | None,
    warn: Callable[[str], None] | None = None,
) -> dict[str, tuple[Band, ...]]:
    """Return the bands of each access point area, strongest first."""
    say = warn or (lambda message: None)
    result: dict[str, tuple[Band, ...]] = {}
    for area, items in ((block or {}).get(CONF_SIGNAL_BANDS) or {}).items():
        area = str(area).strip()
        bands: list[Band] = []
        for item in items or []:
            if not isinstance(item, Mapping) or set(item) - {CONF_MIN, CONF_ROOMS}:
                say(f"signal_bands {area}: entry {item!r} ignored")
                continue
            rooms = _rooms(item.get(CONF_ROOMS))
            if not rooms:
                say(f"signal_bands {area}: entry {item!r} has no rooms, ignored")
                continue
            floor = item.get(CONF_MIN)
            try:
                floor = None if floor is None else float(floor)
            except (TypeError, ValueError):
                say(f"signal_bands {area}: min {floor!r} is not a number, ignored")
                continue
            bands.append(Band(floor, rooms))
        bounded = sorted((b for b in bands if b.min is not None),
                         key=lambda b: b.min, reverse=True)
        catch_all = [b for b in bands if b.min is None]
        if len(catch_all) > 1:
            say(f"signal_bands {area}: more than one entry without min; "
                "only the first is used")
        if bounded or catch_all:
            result[area] = tuple(bounded + catch_all[:1])
    return result


def band_rooms(
    bands: Mapping[str, tuple[Band, ...]],
    ap_area: str | None,
    signal: float | None,
    *,
    canonical: Callable[[str], str | None],
) -> tuple[str, ...]:
    """Return the rooms allowed for a signal on the AP in ``ap_area``.

    Empty if the area has no bands or no band matches. ``canonical`` maps an
    area name to the Home Assistant area name (None if there is no such area).
    """
    here = canonical(ap_area) if ap_area else None
    if here is None:
        return ()
    level = 0.0 if signal is None else float(signal)
    for area, area_bands in bands.items():
        if canonical(area) != here:
            continue
        for band in area_bands:
            if band.min is None or level >= band.min:
                return band.rooms
    return ()
