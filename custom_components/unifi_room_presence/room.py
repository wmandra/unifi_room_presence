"""Work out a room for a tracker. Pure helpers, no Home Assistant imports."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RoomResult:
    """What the lookup found. Fields are None when a step found nothing."""

    room: str | None = None
    ap_mac: str | None = None
    ap_name: str | None = None


def find_room(
    tracker_state: str | None,
    attributes: Mapping[str, Any],
    find_ap: Callable[[str], tuple[str, str | None] | None],
) -> RoomResult:
    """Return the room of the access point a connected tracker is on.

    ``find_ap`` takes an AP MAC and returns ``(AP name, area name or None)`` for
    the matching access point device, or None if there is no such device.
    Nothing is returned (an empty result) for a tracker that is not connected,
    an AP that is not found, or an AP with no area.
    """
    if tracker_state != "home":
        return RoomResult()
    ap_mac = attributes.get("ap_mac")
    if not ap_mac:
        return RoomResult()
    found = find_ap(ap_mac)
    if found is None:
        return RoomResult(ap_mac=ap_mac)
    ap_name, area = found
    return RoomResult(room=area or None, ap_mac=ap_mac, ap_name=ap_name)
