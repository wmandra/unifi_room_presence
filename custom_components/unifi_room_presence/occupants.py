"""Who is in a room. Pure helpers, no Home Assistant imports."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class Observation:
    """One tracker's answer for a person: a room (None if it has none)."""

    person: str
    room: str | None
    confidence: int
    updated: float
    tracker: str | None = None


def winners(observations: Iterable[Observation]) -> dict[str, Observation]:
    """Return each person's most confident observation.

    A tracker without a room does not compete. Equal confidence goes to the
    one updated last. A person with no tracker that has a room is left out.
    """
    best: dict[str, Observation] = {}
    for item in observations:
        if not item.room:
            continue
        current = best.get(item.person)
        if current is None or (item.confidence, item.updated) > (
            current.confidence,
            current.updated,
        ):
            best[item.person] = item
    return best


def winning_rooms(observations: Iterable[Observation]) -> dict[str, str]:
    """Return each person's room, from their most confident tracker."""
    return {p: o.room for p, o in winners(observations).items() if o.room}


def occupants(room: str, observations: Iterable[Observation]) -> tuple[str, ...]:
    """Return the people whose winning room is ``room``, ignoring case."""
    wanted = room.strip().casefold()
    return tuple(
        sorted(
            person
            for person, where in winning_rooms(observations).items()
            if where.strip().casefold() == wanted
        )
    )
