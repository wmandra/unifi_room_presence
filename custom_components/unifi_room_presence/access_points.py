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
signal meets wins. An entry without ``min`` catches everything. A band can
name a ``radio`` (``2_4ghz``, ``5ghz`` or ``6ghz``): a client on that radio
is checked against the bands of its radio and the bands without ``radio``
together, ordered by ``min``; at an equal ``min`` the band of its radio goes
first. A band can also carry a ``penalty``, taken off the
confidence of a placement made from that band, and ``must_be_on`` (``false``
skips the ``must_be_on`` test of the rooms in that band, ``true`` forces it,
left out each room keeps its own setting), for example a very strong signal
that places someone in a room whose occupancy sensor is off. A missing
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
CONF_RADIO = "radio"
CONF_PENALTY = "penalty"
CONF_MUST_BE_ON = "must_be_on"

# The name of a radio in a band, and the controller's name for it (the tracker's
# ``radio`` attribute).
RADIOS = {"2_4ghz": "ng", "5ghz": "na", "6ghz": "6e"}


@dataclass(frozen=True)
class Band:
    """One band: rooms allowed while the signal is at least ``min``.

    No rooms (``rooms: []``) is an empty band: the answer is unknown.
    """

    min: float | None
    rooms: tuple[str, ...]
    radio: str | None = None  # the controller's name (ng, na, 6e); None: any radio
    penalty: int = 0          # taken off the confidence of a placement from this band
    must_be_on: bool | None = None  # None: each room's own setting; False skips the test, True forces it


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


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("true", "yes", "on", "1")
    return bool(value)


def _radio_name(value: Any) -> str | None:
    """Return the controller's name for a radio written in a band, or None."""
    return RADIOS.get(str(value).strip().lower().replace(".", "_"))


def _parse_bands(
    area: str, items: Any, say: Callable[[str], None]
) -> tuple[Band, ...]:
    bands: list[Band] = []
    for item in items or []:
        allowed = {CONF_MIN, CONF_ROOMS, CONF_RADIO, CONF_PENALTY, CONF_MUST_BE_ON}
        if not isinstance(item, Mapping) or set(item) - allowed:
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
        radio = None
        if item.get(CONF_RADIO) is not None:
            radio = _radio_name(item[CONF_RADIO])
            if radio is None:
                say(
                    f"access_points {area}: radio {item[CONF_RADIO]!r} is not one of "
                    f"{', '.join(RADIOS)}, band ignored"
                )
                continue
        penalty = 0
        if item.get(CONF_PENALTY) is not None:
            try:
                penalty = int(round(float(item[CONF_PENALTY])))
                if penalty < 0:
                    raise ValueError
            except (TypeError, ValueError):
                say(
                    f"access_points {area}: penalty {item[CONF_PENALTY]!r} is not a "
                    "number of 0 or more, ignored"
                )
                penalty = 0
        must_be_on = _truthy(item[CONF_MUST_BE_ON]) if item.get(CONF_MUST_BE_ON) is not None else None
        bands.append(Band(floor, rooms, radio, penalty, must_be_on))
    # Each radio (and the bands without one) is its own list: strongest first,
    # and at most one band without min, last.
    ordered: list[Band] = []
    for radio in (None, *RADIOS.values()):
        group = [b for b in bands if b.radio == radio]
        bounded = sorted(
            (b for b in group if b.min is not None), key=lambda b: b.min, reverse=True
        )
        catch_all = [b for b in group if b.min is None]
        if len(catch_all) > 1:
            say(
                f"access_points {area}: more than one band without min"
                f"{'' if radio is None else f' for {radio}'}; only the first is used"
            )
        ordered += bounded + catch_all[:1]
    return tuple(ordered)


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
    penalty: int = 0
    must_be_on: bool | None = None  # the band's own must_be_on for its rooms; None: each room's own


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


def bands_for(config: AccessPointConfig, radio: str | None) -> tuple[Band, ...]:
    """Return the bands a client on ``radio`` is checked against, strongest first.

    The bands without a radio and the bands for that radio, together. Bands
    are ordered by their floor, strongest first; at an equal floor the band for
    the radio goes first. Bands without a floor come last, the radio's own
    before the plain one. ``radio`` is the controller's name (ng, na, 6e); an
    unknown radio uses the bands without a radio only.
    """
    own = [b for b in config.bands if b.radio is None or (radio and b.radio == radio)]
    bounded = sorted(
        (b for b in own if b.min is not None),
        key=lambda b: (-b.min, b.radio is None),
    )
    catch_all = sorted((b for b in own if b.min is None), key=lambda b: b.radio is None)
    return tuple(bounded + catch_all)


def match_band(
    config: AccessPointConfig, signal: float | None, radio: str | None = None
) -> BandMatch | None:
    """Return the first band the signal reaches, or None if none.

    A missing signal counts as 0 dBm, the strongest band. The signal is near an
    edge when it is less than 3 dB above the band's floor, or within 3 dB below
    the floor of the next stronger band; a lone band has no edge.
    """
    level = 0.0 if signal is None else float(signal)
    bands = bands_for(config, radio)
    for index, band in enumerate(bands):
        if band.min is None or level >= band.min:
            edge = len(bands) > 1 and (
                (band.min is not None and level - band.min < 3)
                or (index > 0 and bands[index - 1].min - level <= 3)
            )
            return BandMatch(band.rooms, edge, band.penalty, band.must_be_on)
    return None


def band_rooms(
    access_points: Mapping[str, AccessPointConfig],
    ap_area: str | None,
    signal: float | None,
    *,
    canonical: Callable[[str], str | None],
    radio: str | None = None,
) -> tuple[str, ...]:
    """Return the rooms allowed for a signal on the AP in ``ap_area``.

    Empty if the area has no bands or no band matches.
    """
    config = lookup(access_points, ap_area, canonical=canonical)
    match = match_band(config, signal, radio) if config else None
    return match.rooms if match else ()
