"""Short-lived sightings of a person in a room (Face ID and the like).

Pure helpers, no Home Assistant imports. A sighting says "this person was seen
in this room" and holds for a number of seconds. Several can overlap: the
newest one that has not expired wins, and an older one that is still fresh
takes over again when a newer one runs out.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Sighting:
    """One report."""

    room: str
    set_at: float
    expires_at: float


class SightingStore:
    """The sightings of every person, in memory."""

    def __init__(self) -> None:
        self._items: dict[str, list[Sighting]] = {}

    def report(self, person: str, room: str, hold: float, now: float) -> Sighting:
        """Record a sighting that holds for ``hold`` seconds from ``now``."""
        sighting = Sighting(room, now, now + hold)
        items = [s for s in self._items.get(person, []) if s.expires_at > now]
        items.append(sighting)
        self._items[person] = items
        return sighting

    def active(self, person: str, now: float) -> Sighting | None:
        """Return the newest sighting of the person that has not expired."""
        items = [s for s in self._items.get(person, []) if s.expires_at > now]
        if items:
            self._items[person] = items
        else:
            self._items.pop(person, None)
        newest: Sighting | None = None
        for item in items:
            if newest is None or item.set_at >= newest.set_at:
                newest = item
        return newest
