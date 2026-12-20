"""Entities on the controller and access point devices: clients, status, people not placed."""

from __future__ import annotations

from collections.abc import Callable
import re
from typing import Any

from aiounifi.interfaces.api_handlers import ItemEvent
from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_STATE_CHANGED, EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN, KIND_ROOM
from .hub import Hub
from .image import wlan_device_info, wlan_wanted
from .room_people import people_not_placed

STATE_CONNECTED = 1  # the controller's device state for a connected device

_MAC = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$", re.IGNORECASE)


def ap_macs(hub: Hub) -> dict[str, Any]:
    """Return the access points the controller knows, by MAC."""
    found: dict[str, Any] = {}
    for device in hub.api.devices.values():
        raw = device.raw
        if raw.get("type") == "uap" and raw.get("mac"):
            found[raw["mac"]] = device
    return found


def ap_device_removable(hub: Hub, device: Any) -> bool:
    """Return True for an access point device the controller no longer lists.

    An access point device has the access point's MAC as its identifier (rooms,
    WLANs and the controller have other identifiers). An access point that was
    forgotten in the controller, or replaced, stays in Home Assistant with its
    entities until the user deletes the device. Nothing is offered while the
    controller cannot be reached, because its device list is then unknown.
    """
    if not hub.available:
        return False
    live = {mac.lower() for mac in ap_macs(hub)}
    for domain, ident in device.identifiers:
        if domain == DOMAIN and _MAC.match(str(ident)):
            return str(ident).lower() not in live
    return False


def clients_on(hub: Hub, ap_mac: str) -> int:
    """Return how many clients the controller reports on an access point."""
    return sum(
        1 for client in hub.api.clients.values() if client.raw.get("ap_mac") == ap_mac
    )


def trackers_on(hub: Hub, ap_mac: str) -> list[Any]:
    """Return the connected trackers of this integration that are on an access point."""
    return [
        tracker
        for mac, tracker in hub.trackers.items()
        if tracker.is_connected and hub.client_raw(mac).get("ap_mac") == ap_mac
    ]


@callback
def async_setup_ap_entities(
    hass: HomeAssistant,
    entry: ConfigEntry,
    hub: Hub,
    async_add_entities: AddConfigEntryEntitiesCallback,
    factory: Callable[[Hub, str], Any],
) -> None:
    """Add an entity for each access point, now and as the controller adds more."""
    added: set[str] = set()

    @callback
    def _sync(*_: Any) -> None:
        new = [factory(hub, mac) for mac in ap_macs(hub) if mac not in added]
        added.update(entity.ap_mac for entity in new)
        if new:
            async_add_entities(new)

    _sync()
    entry.async_on_unload(hub.api.devices.subscribe(_sync, (ItemEvent.ADDED,)))


def clients_on_ssid(hub: Hub, ssid: str) -> int:
    """Return how many wireless clients the controller reports on an SSID."""
    return sum(
        1
        for client in hub.api.clients.values()
        if not client.raw.get("is_wired") and client.raw.get("essid") == ssid
    )


@callback
def async_setup_wlan_entities(
    entry: ConfigEntry,
    hub: Hub,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a clients sensor for each WLAN that has a device, now and as WLANs appear."""
    added: set[str] = set()

    @callback
    def _sync(*_: Any) -> None:
        new = [
            WlanClients(hub, wlan_id)
            for wlan_id, wlan in hub.api.wlans.items()
            if wlan_id not in added and wlan_wanted(hub, wlan.raw)
        ]
        added.update(entity.wlan_id for entity in new)
        if new:
            async_add_entities(new)

    _sync()
    entry.async_on_unload(
        hub.api.wlans.subscribe(_sync, (ItemEvent.ADDED, ItemEvent.CHANGED))
    )


class WlanClients(SensorEntity):
    """How many wireless clients are on this WLAN's SSID right now."""

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_translation_key = "wlan_clients"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, hub: Hub, wlan_id: str) -> None:
        """Initialize the sensor."""
        self.hub = hub
        self.wlan_id = wlan_id
        raw = hub.api.wlans[wlan_id].raw
        self._attr_unique_id = f"{hub.site}-wlan-{wlan_id}-clients"
        self._attr_device_info = wlan_device_info(hub, wlan_id, raw.get("name"))

    def _ssid(self) -> str | None:
        wlan = self.hub.api.wlans.get(self.wlan_id)
        return wlan.raw.get("name") if wlan is not None else None

    @property
    def available(self) -> bool:
        """Available while the controller is reachable and still lists this WLAN."""
        return self.hub.available and self._ssid() is not None

    @property
    def native_value(self) -> int | None:
        """Return the number of clients on this SSID (counted by name)."""
        ssid = self._ssid()
        return None if ssid is None else clients_on_ssid(self.hub, ssid)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the SSID the clients are counted on."""
        return {"ssid": self._ssid()}

    @callback
    def _update(self, *_: Any) -> None:
        self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        """Follow the clients and the WLAN."""
        self.async_on_remove(
            self.hub.api.clients.subscribe(
                self._update, (ItemEvent.ADDED, ItemEvent.CHANGED, ItemEvent.DELETED)
            )
        )
        self.async_on_remove(
            self.hub.api.wlans.subscribe(
                self._update, id_filter=self.wlan_id
            )
        )


class _ApEntity:
    """What the access point entities share."""

    _attr_should_poll = False
    _attr_has_entity_name = True

    def __init__(self, hub: Hub, ap_mac: str) -> None:
        """Initialize the entity."""
        self.hub = hub
        self.ap_mac = ap_mac
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, ap_mac)})

    def _device(self) -> Any:
        return self.hub.api.devices.get(self.ap_mac)

    @property
    def available(self) -> bool:
        """Available while the controller is reachable and still lists this access point."""
        return self.hub.available and self._device() is not None


class ApClients(_ApEntity, SensorEntity):
    """How many clients are on this access point, and which of them are people."""

    _attr_translation_key = "ap_clients"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, hub: Hub, ap_mac: str) -> None:
        """Initialize the sensor."""
        super().__init__(hub, ap_mac)
        self._attr_unique_id = f"{ap_mac}-clients"

    @property
    def native_value(self) -> int:
        """Return the number of clients the controller reports on this access point."""
        return clients_on(self.hub, self.ap_mac)

    def _people_and_guests(self) -> tuple[list[str], list[str]]:
        people: set[str] = set()
        guests: list[str] = []
        for tracker in trackers_on(self.hub, self.ap_mac):
            person = self.hub.person_for(tracker.entity_id)
            if person:
                people.add(person)
            if tracker.is_guest:
                guests.append(tracker.entity_id)
        return sorted(people), sorted(guests)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the people and guest devices on this access point."""
        people, guests = self._people_and_guests()
        return {
            "people": people,
            "names": [self._name(person) for person in people],
            "guests": guests,
        }

    def _name(self, person: str) -> str:
        state = self.hass.states.get(person)
        name = state.attributes.get("friendly_name") if state else None
        return str(name) if name else person.split(".", 1)[-1]

    @callback
    def _update(self, *_: Any) -> None:
        self.async_write_ha_state()

    @callback
    def _is_person(self, data: Any) -> bool:
        """Event filter: a person entity changed. Home Assistant needs it to be a callback."""
        return str(data["entity_id"]).startswith("person.")

    async def async_added_to_hass(self) -> None:
        """Follow the clients, the people and the trackers."""
        self.async_on_remove(
            self.hub.api.clients.subscribe(self._update, (ItemEvent.ADDED, ItemEvent.CHANGED, ItemEvent.DELETED))
        )
        self.async_on_remove(
            self.hub.api.devices.subscribe(self._update, (ItemEvent.ADDED, ItemEvent.DELETED))
        )
        self.async_on_remove(
            self.hass.bus.async_listen(
                EVENT_STATE_CHANGED,
                self._update,
                event_filter=self._is_person,
            )
        )
        for signal in (self.hub.signal_summary, self.hub.signal_guests):
            self.async_on_remove(
                async_dispatcher_connect(self.hass, signal, self._update)
            )


class ApStatus(_ApEntity, BinarySensorEntity):
    """On while the controller reports this access point connected and adopted."""

    _attr_translation_key = "ap_status"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, hub: Hub, ap_mac: str) -> None:
        """Initialize the sensor."""
        super().__init__(hub, ap_mac)
        self._attr_unique_id = f"{ap_mac}-status"

    def _raw(self) -> dict[str, Any]:
        device = self._device()
        return device.raw if device is not None else {}

    @property
    def is_on(self) -> bool:
        """Return True when the controller says the access point is connected and adopted."""
        raw = self._raw()
        return raw.get("state") == STATE_CONNECTED and bool(raw.get("adopted"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return whether the access point is adopted and the controller's state code."""
        raw = self._raw()
        return {"adopted": bool(raw.get("adopted")), "state": raw.get("state")}

    @callback
    def _update(self, *_: Any) -> None:
        self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        """Follow the controller's device updates."""
        self.async_on_remove(
            self.hub.api.devices.subscribe(
                self._on_device,
                (ItemEvent.ADDED, ItemEvent.CHANGED, ItemEvent.DELETED),
            )
        )

    @callback
    def _on_device(self, event: ItemEvent, obj_id: str) -> None:
        if obj_id == self.ap_mac:
            self.async_write_ha_state()


class UnknownLocation(SensorEntity):
    """How many people are home with no room; diagnostic and off by default."""

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_translation_key = "unknown_location"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False

    def __init__(self, hub: Hub) -> None:
        """Initialize the sensor."""
        self.hub = hub
        self._attr_unique_id = f"{hub.site}-unknown-location"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, hub.controller_id)})

    @property
    def available(self) -> bool:
        """Never unavailable: it reports the state of the integration."""
        return True

    @property
    def native_value(self) -> int:
        """Return the number of people who are home but have no room."""
        return len(people_not_placed(self.hass))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return those people and their names."""
        people = people_not_placed(self.hass)
        names = []
        for person in people:
            state = self.hass.states.get(person)
            name = state.attributes.get("friendly_name") if state else None
            names.append(str(name) if name else person.split(".", 1)[-1])
        return {"people": people, "names": names}

    @callback
    def _is_input(self, data: Any) -> bool:
        entity_id: str = data["entity_id"]
        if entity_id.startswith("person."):
            return True
        if not entity_id.startswith("sensor."):
            return False
        reg = er.async_get(self.hass).async_get(entity_id)
        return (
            reg is not None
            and reg.platform == DOMAIN
            and reg.unique_id.endswith(f"-{KIND_ROOM}")
        )

    @callback
    def _update(self, *_: Any) -> None:
        self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        """Follow the people and the Room sensors."""
        self.async_on_remove(
            self.hass.bus.async_listen(
                EVENT_STATE_CHANGED, self._update, event_filter=self._is_input
            )
        )
