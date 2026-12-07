"""Per-person configuration from the ``unifi_room_presence:`` YAML block.

Pure helpers, no Home Assistant imports. The block lives in a package file:

    unifi_room_presence:
      people:
        person.alice:
          bedroom: master bedroom
          almost_never: [basement, garage]
          night_avoid: [foyer]
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

CONF_PEOPLE = "people"
CONF_BEDROOM = "bedroom"
CONF_ALMOST_NEVER = "almost_never"
CONF_NIGHT_AVOID = "night_avoid"


@dataclass(frozen=True)
class PersonConfig:
    """What the room finder needs to know about one person."""

    bedroom: str | None = None
    almost_never: tuple[str, ...] = ()
    night_avoid: tuple[str, ...] = ()

    def as_attributes(self) -> dict[str, Any]:
        """Return the values as plain attributes."""
        return {
            CONF_BEDROOM: self.bedroom,
            CONF_ALMOST_NEVER: list(self.almost_never),
            CONF_NIGHT_AVOID: list(self.night_avoid),
        }


def _rooms(value: Any) -> tuple[str, ...]:
    """Return a tuple of room names from a list, a single name or nothing."""
    if value is None:
        return ()
    if isinstance(value, str):
        value = [value]
    rooms = (str(item).strip() for item in value)
    return tuple(room for room in rooms if room)


def parse_people(block: Mapping[str, Any] | None) -> dict[str, PersonConfig]:
    """Return the configuration of each person, keyed by person entity ID."""
    people: dict[str, PersonConfig] = {}
    for entity_id, raw in ((block or {}).get(CONF_PEOPLE) or {}).items():
        raw = raw or {}
        bedroom = raw.get(CONF_BEDROOM)
        bedroom = str(bedroom).strip() if bedroom is not None else None
        people[str(entity_id).lower()] = PersonConfig(
            bedroom=bedroom or None,
            almost_never=_rooms(raw.get(CONF_ALMOST_NEVER)),
            night_avoid=_rooms(raw.get(CONF_NIGHT_AVOID)),
        )
    return people
