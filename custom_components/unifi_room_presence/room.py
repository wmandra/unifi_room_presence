"""Work out a room for a tracker. Pure helpers, no Home Assistant imports."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any


# Confidence (percent) of the radio step, from the macro's table.
CONFIDENCE_RADIO = 90
# The basis of an unknown room because the signal is too old (max_stale_signal).
BASIS_STALE = "stale"


@dataclass(frozen=True)
class RoomResult:
    """What the lookup found. Fields are None when a step found nothing."""

    room: str | None = None
    ap_mac: str | None = None
    ap_name: str | None = None
    basis: str | None = None
    confidence: int = 0
    candidates: tuple[str, ...] = ()


def find_room(
    tracker_state: str | None,
    attributes: Mapping[str, Any],
    find_ap: Callable[[str], tuple[str, str | None] | None],
    *,
    sighting: Any = None,
    radio_rule: Callable[[str | None, str | None, float | None], str | None] | None = None,
    placer: Callable[[str | None, float | None], RoomResult | None] | None = None,
) -> RoomResult:
    """Return the room of a tracker.

    Steps, in order, the first to give a room wins:
    0. the best sighting of the person (see ``sightings.py``; it has a
       ``room``, a ``basis`` and a ``confidence``); it trumps everything,
       including a tracker that is not home;
    1. a tracker that is not connected has no room;
    2. the radio rules, if configured (``radio_rule(radio, ap_area, signal)``);
    3. everything from the signal bands on, if configured
       (``placer(ap_area, signal)``, see ``finder.place``; None when the AP's
       area has no configuration);
    then the area of the access point the tracker is on.

    ``find_ap`` takes an AP MAC and returns ``(AP name, area name or None)`` for
    the matching access point device, or None if there is no such device.
    Nothing is returned (an empty result) for a tracker that is not connected,
    an AP that is not found, or an AP with no area.
    """
    if sighting is not None:
        return RoomResult(
            room=sighting.room, basis=sighting.basis, confidence=sighting.confidence
        )
    if tracker_state != "home":
        return RoomResult()
    ap_mac = attributes.get("ap_mac")
    if not ap_mac:
        return RoomResult()
    found = find_ap(ap_mac)
    if found is None:
        return RoomResult(ap_mac=ap_mac)
    ap_name, area = found
    signal = attributes.get("signal")
    try:
        signal = None if signal is None else float(signal)
    except (TypeError, ValueError):
        signal = None
    if radio_rule is not None:
        room = radio_rule(attributes.get("radio"), area, signal)
        if room:
            return RoomResult(
                room, ap_mac, ap_name, basis="radio", confidence=CONFIDENCE_RADIO
            )
    if placer is not None:
        placed = placer(area, signal)
        if placed is not None:
            return replace(placed, ap_mac=ap_mac, ap_name=ap_name)
    return RoomResult(room=area or None, ap_mac=ap_mac, ap_name=ap_name)
