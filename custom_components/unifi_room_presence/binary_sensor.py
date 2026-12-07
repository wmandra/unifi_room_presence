"""Binary sensors: controller connection and guests present."""

from __future__ import annotations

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

from .const import DOMAIN
from .hub import Hub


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
