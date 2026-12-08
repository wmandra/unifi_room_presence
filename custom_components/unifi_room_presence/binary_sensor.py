"""Binary sensors: controller connection, guests present, and room occupancy."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN, KIND_OCCUPIED
from .hub import Hub
from .hub_extras import ApStatus, async_setup_ap_entities
from .room_people import RoomEntity, async_setup_room_entities

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the binary sensors."""
    hub: Hub = entry.runtime_data
    entities: list[BinarySensorEntity] = [ControllerConnection(hub)]
    if hub.track_guests:
        entities.append(GuestsPresent(hub))
    async_add_entities(entities)
    async_setup_room_entities(
        hass, entry, hub, async_add_entities, "binary_sensor", KIND_OCCUPIED, RoomOccupied
    )
    async_setup_ap_entities(hass, entry, hub, async_add_entities, ApStatus)


class _HubEntity(BinarySensorEntity):
    """Base for the entities on the controller device."""

    _attr_should_poll = False
    _attr_has_entity_name = True

    def __init__(self, hub: Hub) -> None:
        """Initialize the entity."""
        self.hub = hub
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, hub.controller_id)})

    @property
    def available(self) -> bool:
        """These entities report the state of the integration, so never go unavailable."""
        return True


class ControllerConnection(_HubEntity):
    """Whether the websocket to the controller is connected."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "controller_connection"

    def __init__(self, hub: Hub) -> None:
        """Initialize the entity."""
        super().__init__(hub)
        self._attr_unique_id = f"{hub.site}-connectivity"

    @property
    def is_on(self) -> bool:
        """Return True while connected."""
        return self.hub.available

    async def async_added_to_hass(self) -> None:
        """Follow the connection state."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, self.hub.signal_reachable, self._update
            )
        )

    @callback
    def _update(self) -> None:
        self.async_write_ha_state()


class GuestsPresent(_HubEntity):
    """On while at least one guest device is home."""

    _attr_translation_key = "guests_present"

    def __init__(self, hub: Hub) -> None:
        """Initialize the entity."""
        super().__init__(hub)
        self._attr_unique_id = f"{hub.site}-guests-present"

    @property
    def is_on(self) -> bool:
        """Return True if any enabled guest tracker is home."""
        return any(
            tracker.is_connected and tracker.is_guest
            for tracker in self.hub.trackers.values()
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the names of the guest devices at home, like Guest devices."""
        return {
            "devices": sorted(
                tracker.display_name
                for tracker in self.hub.trackers.values()
                if tracker.is_connected and tracker.is_guest
            )
        }

    async def async_added_to_hass(self) -> None:
        """Follow the trackers."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, self.hub.signal_summary, self._update
            )
        )

    @callback
    def _update(self) -> None:
        self.async_write_ha_state()


class RoomOccupied(RoomEntity, BinarySensorEntity):
    """Whether a room is occupied: someone is placed there, or its sensor says so."""

    kind = KIND_OCCUPIED
    _attr_device_class = BinarySensorDeviceClass.OCCUPANCY
    _attr_translation_key = "occupied"
    _warned_self = False

    def _sensor_on(self) -> bool:
        sensor = self._occupancy_sensor()
        if sensor and sensor == self.entity_id:
            # It would hold itself on for ever: ignore it, and say so once.
            if not self._warned_self:
                self._warned_self = True
                _LOGGER.error(
                    "%s: the occupancy_sensor of room %s is this sensor itself, so it "
                    "is ignored; point it at a different sensor",
                    self.entity_id,
                    self._area_name,
                )
            return False
        return bool(sensor) and self.hass.states.is_state(sensor, "on")

    @property
    def is_on(self) -> bool:
        """Return True when a person or a guest device is in the room, or its occupancy sensor is on."""
        return self.occupied()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Like the People sensor, but `names` also reads Guest, Clear or Unknown.

        Guest (Guests for more than one) is added when guest devices are placed in the room. With nobody
        and no guest placed, `names` is Clear, or Unknown when the room's
        occupancy sensor is on.
        """
        attrs = super().extra_state_attributes
        if self._guests:
            guests = "Guests" if len(self._guests) > 1 else "Guest"
            attrs["names"] = [*attrs["names"], guests]
        elif not self._people:
            attrs["names"] = "Unknown" if self._sensor_on() else "Clear"
        return attrs
