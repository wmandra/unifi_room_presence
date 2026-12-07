"""Sensor: number of guest devices that are home."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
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
    """Set up the sensors."""
    hub: Hub = entry.runtime_data
    if hub.track_guests:
        async_add_entities([GuestDevices(hub)])


class GuestDevices(SensorEntity):
    """Number of guest devices that are home."""

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_translation_key = "guest_devices"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, hub: Hub) -> None:
        """Initialize the sensor."""
        self.hub = hub
        self._attr_unique_id = f"{hub.site}-guest-devices"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, hub.controller_id)})

    @property
    def available(self) -> bool:
        """Never unavailable: it reports the state of the integration."""
        return True

    def _guests(self) -> list[str]:
        return sorted(
            tracker.display_name
            for tracker in self.hub.trackers.values()
            if tracker.is_connected and tracker.is_guest
        )

    @property
    def native_value(self) -> int:
        """Return the number of guest devices at home."""
        return len(self._guests())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the names of the guest devices at home."""
        return {"devices": self._guests()}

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
