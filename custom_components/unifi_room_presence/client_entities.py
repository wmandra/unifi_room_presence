"""Entities that hang off the device of an enabled client tracker."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import guest
from .const import CLIENT_KINDS, DOMAIN
from .hub import Hub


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
