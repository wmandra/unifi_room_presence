"""Per access point configuration: signal bands and fallbacks.

Pure helpers, no Home Assistant imports. The optional block looks like:

    unifi_room_presence:
      access_points:
        hallway:                       # the area of the access point
          signal_bands:
            - {min: -44, rooms: [hallway, bathroom, master bedroom]}
            - {min: -60, rooms: [front foyer, front porch]}
            - {rooms: [front porch, basement]}   # no min: anything weaker
          fallbacks: [master bedroom, east bedroom]

Bands are checked strongest to weakest; the first whose ``min`` (dBm) the
signal meets wins. An entry without ``min`` catches everything. A missing
signal counts as 0 dBm, the strongest band, as the macro does. Room order is
kept. Room names are free text. ``fallbacks`` are rooms added back when
nothing else is left (not used yet).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

CONF_ACCESS_POINTS = "access_points"
CONF_SIGNAL_BANDS = "signal_bands"
CONF_FALLBACKS = "fallbacks"
CONF_MIN = "min"
CONF_ROOMS = "rooms"


@dataclass(frozen=True)
class Band:
    """One band: rooms allowed while the signal is at least ``min``.

    No rooms (``rooms: []``) is an empty band: the answer is unknown.
    """

    min: float | None
    rooms: tuple[str, ...]


@dataclass(frozen=True)
class AccessPointConfig:
    """What is configured for the access points of one area."""

    bands: tuple[Band, ...] = ()
    fallbacks: tuple[str, ...] = ()


def _rooms(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        value = [value]
    return tuple(str(room).strip() for room in value if str(room).strip())


def _parse_bands(
    area: str, items: Any, say: Callable[[str], None]
) -> tuple[Band, ...]:
    bands: list[Band] = []
    for item in items or []:
        if not isinstance(item, Mapping) or set(item) - {CONF_MIN, CONF_ROOMS}:
            say(f"access_points {area}: band {item!r} ignored")
            continue
        rooms = _rooms(item.get(CONF_ROOMS))
        # An explicit empty list is an empty band: no room at these signals, so
        # the answer is unknown. A missing or blank ``rooms`` is a mistake.
        explicit_empty = isinstance(item.get(CONF_ROOMS), (list, tuple)) and not item[CONF_ROOMS]
        if not rooms and not explicit_empty:
            say(f"access_points {area}: band {item!r} has no rooms, ignored")
            continue
        floor = item.get(CONF_MIN)
        try:
            floor = None if floor is None else float(floor)
        except (TypeError, ValueError):
            say(f"access_points {area}: min {floor!r} is not a number, ignored")
            continue
        bands.append(Band(floor, rooms))
    bounded = sorted(
        (b for b in bands if b.min is not None), key=lambda b: b.min, reverse=True
    )
    catch_all = [b for b in bands if b.min is None]
    if len(catch_all) > 1:
        say(
            f"access_points {area}: more than one band without min; "
            "only the first is used"
        )
    return tuple(bounded + catch_all[:1])


def parse_access_points(
    block: Mapping[str, Any] | None,
    warn: Callable[[str], None] | None = None,
) -> dict[str, AccessPointConfig]:
    """Return the configuration of each access point area."""
    say = warn or (lambda message: None)
    result: dict[str, AccessPointConfig] = {}
    for area, raw in ((block or {}).get(CONF_ACCESS_POINTS) or {}).items():
        area = str(area).strip()
        raw = raw or {}
        if not isinstance(raw, Mapping):
            say(f"access_points {area}: {raw!r} ignored")
            continue
        for key in set(raw) - {CONF_SIGNAL_BANDS, CONF_FALLBACKS}:
            say(f"access_points {area}: unknown option {key!r} ignored")
        bands = _parse_bands(area, raw.get(CONF_SIGNAL_BANDS), say)
        fallbacks = _rooms(raw.get(CONF_FALLBACKS))
        if bands or fallbacks:
            result[area] = AccessPointConfig(bands, fallbacks)
    return result


@dataclass(frozen=True)
class BandMatch:
    """The band a signal falls in, and whether it is close to a band's edge."""

    rooms: tuple[str, ...]
    edge: bool


def lookup(
    access_points: Mapping[str, AccessPointConfig],
    ap_area: str | None,
    *,
    canonical: Callable[[str], str | None],
) -> AccessPointConfig | None:
    """Return the configuration of the AP area, or None.

    ``canonical`` maps an area name to the Home Assistant area name (None if
    there is no such area).
    """
    here = canonical(ap_area) if ap_area else None
    if here is None:
        return None
    for area, config in access_points.items():
        if canonical(area) == here:
            return config
    return None


def match_band(config: AccessPointConfig, signal: float | None) -> BandMatch | None:
    """Return the first band the signal reaches, or None if none.

    A missing signal counts as 0 dBm, the strongest band. The signal is near an
    edge when it is less than 3 dB above the band's floor, or within 3 dB below
    the floor of the next stronger band; a lone band has no edge.
    """
    level = 0.0 if signal is None else float(signal)
    bands = config.bands
    for index, band in enumerate(bands):
        if band.min is None or level >= band.min:
            edge = len(bands) > 1 and (
                (band.min is not None and level - band.min < 3)
                or (index > 0 and bands[index - 1].min - level <= 3)
            )
            return BandMatch(band.rooms, edge)
    return None


def band_rooms(
    access_points: Mapping[str, AccessPointConfig],
    ap_area: str | None,
    signal: float | None,
    *,
    canonical: Callable[[str], str | None],
) -> tuple[str, ...]:
    """Return the rooms allowed for a signal on the AP in ``ap_area``.

    Empty if the area has no bands or no band matches.
    """
    config = lookup(access_points, ap_area, canonical=canonical)
    match = match_band(config, signal) if config else None
    return match.rooms if match else ()
