"""Sensors: the guest summary, and the room and distance of a client."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfLength
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .client_entities import async_setup_client_entities, client_device_info
from .const import DATA_PEOPLE, DOMAIN, KIND_DISTANCE, KIND_ROOM
from .hub import Hub
from .people import PersonConfig
from .room import RoomResult, find_room


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors."""
    hub: Hub = entry.runtime_data
    if hub.track_guests:
        async_add_entities([GuestDevices(hub)])
    async_setup_client_entities(
        hass,
        entry,
        hub,
        "sensor",
        async_add_entities,
        lambda hub, mac: [ClientRoom(hub, mac), ClientDistance(hub, mac)],
    )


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


class ClientRoom(SensorEntity):
    """The room a client is in, for now the area of the access point it is on.

    The lookup: this sensor's device, its device_tracker, the tracker's
    ``ap_mac`` (only present while it is connected), the access point device
    of this integration with that MAC, and that device's area name. Each step
    that finds nothing leaves the state unknown. The ``debug_`` attributes are
    temporary.
    """

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_translation_key = "room"

    def __init__(self, hub: Hub, mac: str) -> None:
        """Initialize the sensor."""
        self.hub = hub
        self.mac = mac
        self._attr_unique_id = f"{mac}-{KIND_ROOM}"
        self._attr_device_info = client_device_info(hub, mac)
        self._result = RoomResult()
        self._person: str | None = None
        self._config: PersonConfig | None = None

    @property
    def available(self) -> bool:
        """Never unavailable."""
        return True

    @property
    def native_value(self) -> str | None:
        """Return the room, or None (shown as unknown) when it is not known."""
        return self._result.room

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return how the room was chosen, and temporary debugging details."""
        attributes: dict[str, Any] = {
            "basis": None,
            "confidence": 0,
            "debug_ap_mac": self._result.ap_mac,
            "debug_ap_device": self._result.ap_name,
            "debug_person": self._person,
        }
        if self._person:
            attributes["debug_config_found"] = self._config is not None
            if self._config is not None:
                attributes.update(
                    {f"debug_{key}": value for key, value in
                     self._config.as_attributes().items()}
                )
        return attributes

    # ------------------------------------------------------------ the lookup

    def _tracker_entity_id(self) -> str | None:
        """Return the entity ID of the device_tracker on this sensor's device."""
        if self.registry_entry is None or not self.registry_entry.device_id:
            return None
        registry = er.async_get(self.hass)
        for reg in er.async_entries_for_device(
            registry, self.registry_entry.device_id
        ):
            if reg.domain == "device_tracker" and reg.platform == DOMAIN:
                return reg.entity_id
        return None

    def _find_ap(self, ap_mac: str) -> tuple[str, str | None] | None:
        """Return the name and area name of this integration's AP device."""
        device = dr.async_get(self.hass).async_get_device(
            identifiers={(DOMAIN, ap_mac)}
        )
        if device is None or self.hub.entry.entry_id not in device.config_entries:
            return None
        area_name = None
        if device.area_id:
            area = ar.async_get(self.hass).async_get_area(device.area_id)
            area_name = area.name if area else None
        return (device.name_by_user or device.name or ap_mac, area_name)

    @callback
    def _refresh(self) -> bool:
        """Look everything up again; return True if anything changed."""
        tracker_id = self._tracker_entity_id()
        state = self.hass.states.get(tracker_id) if tracker_id else None
        result = find_room(
            state.state if state else None,
            state.attributes if state else {},
            self._find_ap,
        )
        person = self.hub.person_for(tracker_id)
        config = self.hass.data.get(DATA_PEOPLE, {}).get(person) if person else None
        changed = (result, person, config) != (
            self._result,
            self._person,
            self._config,
        )
        self._result, self._person, self._config = result, person, config
        return changed

    @callback
    def _on_change(self, *_: Any) -> None:
        """Something the lookup depends on changed."""
        if self._refresh():
            self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        """Follow the tracker, the person links, the configuration and the areas."""
        for signal in (
            self.hub.signal_client(self.mac),
            self.hub.signal_guests,
            self.hub.signal_config,
        ):
            self.async_on_remove(
                async_dispatcher_connect(self.hass, signal, self._on_change)
            )
        for event in (dr.EVENT_DEVICE_REGISTRY_UPDATED, ar.EVENT_AREA_REGISTRY_UPDATED):
            self.async_on_remove(self.hass.bus.async_listen(event, self._on_change))
        self._refresh()


class ClientDistance(SensorEntity):
    """Estimated distance from the access point. A stub: always 0."""

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_translation_key = "ap_distance"
    _attr_device_class = SensorDeviceClass.DISTANCE
    _attr_native_unit_of_measurement = UnitOfLength.METERS

    def __init__(self, hub: Hub, mac: str) -> None:
        """Initialize the sensor."""
        self._attr_unique_id = f"{mac}-{KIND_DISTANCE}"
        self._attr_device_info = client_device_info(hub, mac)

    @property
    def available(self) -> bool:
        """Never unavailable."""
        return True

    @property
    def native_value(self) -> float:
        """Return the distance in metres."""
        return 0

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return how reliable the estimate is."""
        return {"confidence": None}
