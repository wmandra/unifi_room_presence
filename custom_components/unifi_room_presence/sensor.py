"""Sensors: the guest summary, and the room and distance of a client."""

from __future__ import annotations

import time
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_STATE_CHANGED, UnitOfLength
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .access_points import band_rooms
from .client_entities import async_setup_client_entities, client_device_info
from .const import (
    DATA_ACCESS_POINTS,
    DATA_PEOPLE,
    DATA_RADIO,
    DATA_ROOMS,
    DATA_SIGHTINGS,
    DOMAIN,
    KIND_DISTANCE,
    KIND_ROOM,
    SIGNAL_SIGHTING,
)
from .hub import Hub
from .people import PersonConfig
from .radio import radio_room
from .rooms import RoomsConfig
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
        self._sighting: str | None = None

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
            "basis": self._result.basis,
            "confidence": self._result.confidence,
            "debug_ap_mac": self._result.ap_mac,
            "debug_ap_device": self._result.ap_name,
            "debug_person": self._person,
            "debug_candidates": list(self._result.candidates),
        }
        if self._person:
            attributes["debug_sighting"] = self._sighting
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

    def _canonical_area(self, name: str) -> str | None:
        """Return the name of the area called ``name``, or None."""
        area = ar.async_get(self.hass).async_get_area_by_name(name)
        return area.name if area else None

    def _rooms(self) -> RoomsConfig:
        """Return the configured rooms."""
        return self.hass.data.get(DATA_ROOMS) or RoomsConfig({})

    def _room_sensor_on(self, room: str) -> bool:
        """Return True if the room's occupancy sensor is on."""
        config = self._rooms().get(room)
        if config is None or not config.occupancy_sensor:
            return False
        state = self.hass.states.get(config.occupancy_sensor)
        return state is not None and state.state == "on"

    def _room_must_be_on(self, room: str) -> bool:
        """Return True if the room is configured with must_be_on."""
        config = self._rooms().get(room)
        return config is not None and config.must_be_on

    @callback
    def _refresh(self) -> bool:
        """Look everything up again; return True if anything changed."""
        tracker_id = self._tracker_entity_id()
        state = self.hass.states.get(tracker_id) if tracker_id else None
        person = self.hub.person_for(tracker_id)
        config = self.hass.data.get(DATA_PEOPLE, {}).get(person) if person else None
        sighting = None
        if person:
            found = self.hass.data[DATA_SIGHTINGS].active(person, time.time())
            sighting = found.room if found else None
        rules = self.hass.data.get(DATA_RADIO) or {}
        radio_rule = None
        if rules:

            def radio_rule(radio: str | None, ap_area: str | None) -> str | None:
                return radio_room(
                    rules,
                    radio,
                    ap_area,
                    canonical=self._canonical_area,
                    sensor_on=self._room_sensor_on,
                    room_must_be_on=self._room_must_be_on,
                )

        bands = self.hass.data.get(DATA_ACCESS_POINTS) or {}
        bands_rule = None
        if bands:

            def bands_rule(ap_area: str | None, signal: float | None) -> tuple[str, ...]:
                return band_rooms(
                    bands, ap_area, signal, canonical=self._canonical_area
                )

        result = find_room(
            state.state if state else None,
            state.attributes if state else {},
            self._find_ap,
            sighting_room=sighting,
            radio_rule=radio_rule,
            band_rooms=bands_rule,
        )
        changed = (result, person, config, sighting) != (
            self._result,
            self._person,
            self._config,
            self._sighting,
        )
        self._result, self._person, self._config = result, person, config
        self._sighting = sighting
        return changed

    @callback
    def _on_change(self, *_: Any) -> None:
        """Something the lookup depends on changed."""
        if self._refresh():
            self.async_write_ha_state()

    @callback
    def _is_room_sensor_event(self, event_data: Any) -> bool:
        return event_data["entity_id"] in self._rooms().sensors

    async def async_added_to_hass(self) -> None:
        """Follow the tracker, the person links, the configuration and the areas."""
        for signal in (
            self.hub.signal_client(self.mac),
            self.hub.signal_guests,
            self.hub.signal_config,
            SIGNAL_SIGHTING,
        ):
            self.async_on_remove(
                async_dispatcher_connect(self.hass, signal, self._on_change)
            )
        for event in (dr.EVENT_DEVICE_REGISTRY_UPDATED, ar.EVENT_AREA_REGISTRY_UPDATED):
            self.async_on_remove(self.hass.bus.async_listen(event, self._on_change))
        # A radio rule can depend on a room's presence sensor.
        self.async_on_remove(
            self.hass.bus.async_listen(
                EVENT_STATE_CHANGED,
                self._on_change,
                event_filter=self._is_room_sensor_event,
            )
        )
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
