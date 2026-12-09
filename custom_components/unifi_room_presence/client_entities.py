"""Entities that hang off the device of an enabled client tracker."""

from __future__ import annotations

from collections.abc import Callable, Iterable
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import guest
from .const import CLIENT_KINDS, DOMAIN
from .hub import Hub

_LOGGER = logging.getLogger(__name__)

# The value of RegistryEntryDisabler.DEVICE, compared as text so the helpers
# below need no Home Assistant objects to be tested.
DISABLED_BY_DEVICE = "device"


def client_device_info(hub: Hub, mac: str) -> DeviceInfo:
    """Return the device info of a client, the same device its tracker has."""
    # Built in one go: on Home Assistant 2026.12 DeviceInfo is a dataclass and
    # item assignment on it is deprecated.
    kwargs: dict[str, Any] = {
        "connections": {(CONNECTION_NETWORK_MAC, mac)},
        "via_device": (DOMAIN, hub.controller_id),
    }
    raw = hub.client_raw(mac)
    if raw:
        kwargs["name"] = guest.label(raw, mac)
    return DeviceInfo(**kwargs)


def enabled_tracker_macs(hass: HomeAssistant, entry: ConfigEntry) -> set[str]:
    """Return the MACs of the trackers that are enabled."""
    macs: set[str] = set()
    for reg in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id):
        if reg.domain != "device_tracker" or reg.platform != DOMAIN:
            continue
        if reg.disabled_by is not None:
            continue
        mac = guest.mac_from_unique_id(reg.unique_id)
        if mac is not None:
            macs.add(mac)
    return macs


@callback
def async_setup_client_entities(
    hass: HomeAssistant,
    entry: ConfigEntry,
    hub: Hub,
    domain: str,
    async_add_entities: AddConfigEntryEntitiesCallback,
    factory: Callable[[Hub, str], list[Entity]],
) -> None:
    """Add this platform's entities for every enabled tracker.

    The entities exist only while the tracker is enabled: those left behind by
    a tracker that was disabled are removed here, and a tracker enabled later
    announces itself.
    """
    enabled = enabled_tracker_macs(hass, entry)

    registry = er.async_get(hass)
    for reg in er.async_entries_for_config_entry(registry, entry.entry_id):
        if reg.domain != domain:
            continue
        parts = guest.client_unique_id_parts(reg.unique_id)
        if parts and parts[1] in CLIENT_KINDS and parts[0] not in enabled:
            registry.async_remove(reg.entity_id)

    added: set[str] = set()

    @callback
    def _add(mac: str) -> None:
        if mac in added:
            return
        added.add(mac)
        async_add_entities(factory(hub, mac))

    for mac in enabled:
        _add(mac)
    entry.async_on_unload(
        async_dispatcher_connect(hass, hub.signal_tracker_added, _add)
    )


def stuck_entity_ids(
    entries: Iterable[Any], device_enabled: Callable[[str], bool]
) -> list[str]:
    """Return the entities that are disabled by a device that is enabled.

    Home Assistant marks an entity "disabled by device" when its device is
    disabled, and only flips it back at the moment the device is enabled. An
    entity registered in between (the room, distance and correction entities
    are made when a tracker is enabled) stays marked, and the user cannot
    enable it, because its device is not disabled.
    """
    return [
        entry.entity_id
        for entry in entries
        if entry.disabled_by == DISABLED_BY_DEVICE
        and entry.device_id
        and device_enabled(entry.device_id)
    ]


@callback
def async_reenable_stuck_entities(hass: HomeAssistant, entry: ConfigEntry) -> list[str]:
    """Enable this integration's entities that are stuck "disabled by device"."""
    registry = er.async_get(hass)
    devices = dr.async_get(hass)

    def _device_enabled(device_id: str) -> bool:
        device = devices.async_get(device_id)
        return device is not None and device.disabled_by is None

    stuck = stuck_entity_ids(
        er.async_entries_for_config_entry(registry, entry.entry_id), _device_enabled
    )
    for entity_id in stuck:
        _LOGGER.debug("Enabling %s: disabled by a device that is enabled", entity_id)
        registry.async_update_entity(entity_id, disabled_by=None)
    return stuck


def client_device_removable(device: Any, enabled_macs: set[str]) -> bool:
    """Return True for a client device whose tracker is not enabled.

    A client device has a MAC connection and none of the integration's own
    identifiers (access points, rooms, WLANs and the controller have those).
    Deleting it removes the disabled tracker too; the controller brings the
    client back later as a new, disabled tracker.
    """
    macs = {
        str(value).lower()
        for kind, value in device.connections
        if kind == CONNECTION_NETWORK_MAC
    }
    if not macs:
        return False
    if any(domain == DOMAIN for domain, _ in device.identifiers):
        return False
    return not macs & {mac.lower() for mac in enabled_macs}
