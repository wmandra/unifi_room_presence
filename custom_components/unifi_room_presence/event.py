"""Event entities: a person entering or leaving a room."""

from __future__ import annotations

from typing import Any

from homeassistant.components.event import EventEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import KIND_ENTERED_LEFT
from .hub import Hub
from .room_people import RoomEntity, async_setup_room_entities

EVENT_ENTERED = "person_entered"
EVENT_LEFT = "person_left"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the room event entities."""
    hub: Hub = entry.runtime_data
    async_setup_room_entities(
        hass, entry, hub, async_add_entities, "event", KIND_ENTERED_LEFT, RoomEnteredLeft
    )


class RoomEnteredLeft(RoomEntity, EventEntity):
    """Fires when a person is placed in the room or no longer is.

    Event data: ``person`` (the person entity) and ``name``. Nothing fires for
    who is already there when the entity starts, or while Home Assistant is
    still starting.
    """

    kind = KIND_ENTERED_LEFT
    _attr_translation_key = "entered_or_left"
    _attr_event_types = [EVENT_ENTERED, EVENT_LEFT]

    def __init__(self, hub: Hub, area: ar.AreaEntry) -> None:
        """Initialize the entity."""
        super().__init__(hub, area)
        self._watching = False

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """No attributes besides the event's own."""
        return {}

    @callback
    def _refresh(self) -> None:
        before = set(self._people)
        super()._refresh()
        if not (self._watching and self.hass.is_running):
            return
        now = set(self._people)
        for person in sorted(now - before):
            self._trigger_event(EVENT_ENTERED, {"person": person, "name": self._name(person)})
        for person in sorted(before - now):
            self._trigger_event(EVENT_LEFT, {"person": person, "name": self._name(person)})

    async def async_added_to_hass(self) -> None:
        """Take the first reading silently, then report changes."""
        await super().async_added_to_hass()
        self._watching = True
