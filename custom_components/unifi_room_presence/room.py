"""Work out a room for a tracker. Pure helpers, no Home Assistant imports."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any


# Confidence (percent) of the steps decided so far, from the macro's table.
CONFIDENCE_FACE = 95
CONFIDENCE_RADIO = 90
CONFIDENCE_ORDER = 35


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
    sighting_room: str | None = None,
    radio_rule: Callable[[str | None, str | None], str | None] | None = None,
    band_rooms: Callable[[str | None, float | None], tuple[str, ...]] | None = None,
) -> RoomResult:
    """Return the room of a tracker.

    Steps, in order, the first to give a room wins:
    0. a fresh sighting of the person (Face ID); it trumps everything,
       including a tracker that is not home;
    1. a tracker that is not connected has no room;
    2. the radio rules, if configured (``radio_rule(radio, ap_area)``);
    3. the signal bands, if configured (``band_rooms(ap_area, signal)``): the
       candidate rooms; until the later steps exist the first one is taken
       (basis ``order``);
    then the area of the access point the tracker is on.

    ``find_ap`` takes an AP MAC and returns ``(AP name, area name or None)`` for
    the matching access point device, or None if there is no such device.
    Nothing is returned (an empty result) for a tracker that is not connected,
    an AP that is not found, or an AP with no area.
    """
    if sighting_room:
        return RoomResult(
            room=sighting_room, basis="face", confidence=CONFIDENCE_FACE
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
    if radio_rule is not None:
        room = radio_rule(attributes.get("radio"), area)
        if room:
            return RoomResult(
                room, ap_mac, ap_name, basis="radio", confidence=CONFIDENCE_RADIO
            )
    if band_rooms is not None:
        signal = attributes.get("signal")
        try:
            signal = None if signal is None else float(signal)
        except (TypeError, ValueError):
            signal = None
        rooms = band_rooms(area, signal)
        if rooms:
            return RoomResult(
                rooms[0], ap_mac, ap_name, basis="order",
                confidence=CONFIDENCE_ORDER, candidates=rooms,
            )
    return RoomResult(room=area or None, ap_mac=ap_mac, ap_name=ap_name)
