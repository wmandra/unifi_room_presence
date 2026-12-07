"""Device trackers for the wireless clients of the controller."""

from __future__ import annotations

from datetime import datetime
import time
from typing import Any

from aiounifi.errors import AiounifiException
from aiounifi.interfaces.api_handlers import ItemEvent

from homeassistant.components.device_tracker import ScannerEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_platform, entity_registry as er
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later

from . import guest
from .const import (
    CLIENT_CONNECTED_ATTRIBUTES,
    CLIENT_STATIC_ATTRIBUTES,
    DOMAIN,
    UNRECORDED_ATTRIBUTES,
)
from .hub import Hub


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create trackers for known clients and for clients that connect later."""
    hub: Hub = entry.runtime_data

    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service(
        "reconnect_client", {}, "async_reconnect_client"
    )

    # Trackers that exist in the registry, so a client that is away keeps its
    # entity after a restart. The ones disabled in the UI are skipped by HA.
    initial: list[ClientTracker] = []
    registry = er.async_get(hass)
    for reg in er.async_entries_for_config_entry(registry, entry.entry_id):
        if reg.domain != "device_tracker" or reg.platform != DOMAIN:
            continue
        mac = guest.mac_from_unique_id(reg.unique_id)
        if mac is not None and mac not in hub.seen_macs:
            hub.seen_macs.add(mac)
            initial.append(ClientTracker(hub, mac))

    # Clients connected right now that pass the SSID and guest filters.
    for mac, client in hub.api.clients.items():
        if mac not in hub.seen_macs and hub.client_allowed(client.raw):
            hub.seen_macs.add(mac)
            initial.append(ClientTracker(hub, mac))
    async_add_entities(initial)

    @callback
    def _client_event(event: ItemEvent, mac: str) -> None:
        client = hub.api.clients.get(mac)
        if client is None or mac in hub.seen_macs:
            return
        if hub.client_allowed(client.raw):
            hub.seen_macs.add(mac)
            async_add_entities([ClientTracker(hub, mac)])

    entry.async_on_unload(
        hub.api.clients.subscribe(_client_event, (ItemEvent.ADDED, ItemEvent.CHANGED))
    )


class ClientTracker(ScannerEntity):
    """A wireless client of the controller."""

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_name = None
    _unrecorded_attributes = UNRECORDED_ATTRIBUTES

    def __init__(self, hub: Hub, mac: str) -> None:
        """Initialize the tracker."""
        self.hub = hub
        self.mac = mac
        self._connected = False
        self._cancel_timer: CALLBACK_TYPE | None = None
        self._last_summary: tuple[bool, bool] | None = None

        raw = hub.client_raw(mac)
        self._attr_unique_id = f"{hub.site}-{mac}"
        self._attr_entity_registry_enabled_default = hub.enable_new_trackers
        device: DeviceInfo = DeviceInfo(
            connections={(CONNECTION_NETWORK_MAC, mac)},
            via_device=(DOMAIN, hub.controller_id),
        )
        # Without data for the client (it is away) leave the name alone so a
        # name set earlier is not overwritten with the MAC.
        if raw:
            device["name"] = guest.label(raw, mac)
        self._attr_device_info = device

    # ----------------------------------------------------------------- state

    @property
    def available(self) -> bool:
        """Return True while the controller is reachable."""
        return self.hub.available

    @property
    def is_connected(self) -> bool:
        """Return True if the client is home."""
        return self._connected

    @property
    def mac_address(self) -> str:
        """Return the client MAC."""
        return self.mac

    @property
    def ip_address(self) -> str | None:
        """Return the client IP while connected."""
        if not self._connected:
            return None
        return self.hub.client_raw(self.mac).get("ip") or None

    @property
    def hostname(self) -> str | None:
        """Return the client host name."""
        return self.hub.client_raw(self.mac).get("hostname") or None

    @property
    def is_guest(self) -> bool:
        """Return True if the guest rules call this client a guest."""
        return self.hub.is_guest(self.entity_id, self.mac)

    @property
    def display_name(self) -> str:
        """Return a readable name for the guest summary."""
        return guest.label(self.hub.client_raw(self.mac), self.mac)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the client attributes from the controller."""
        raw = self.hub.client_raw(self.mac)
        names = (
            CLIENT_STATIC_ATTRIBUTES + CLIENT_CONNECTED_ATTRIBUTES
            if self._connected
            else CLIENT_STATIC_ATTRIBUTES
        )
        attributes = {key: raw[key] for key in names if key in raw}
        attributes.setdefault("mac", self.mac)
        attributes["guest"] = self.is_guest
        return attributes

    # ------------------------------------------------------------- lifecycle

    async def async_added_to_hass(self) -> None:
        """Subscribe to client updates and hub signals."""
        await super().async_added_to_hass()
        self.hub.trackers[self.mac] = self
        self.async_on_remove(lambda: self.hub.trackers.pop(self.mac, None))
        self.async_on_remove(self._cancel_pending_timer)
        self.async_on_remove(
            self.hub.api.clients.subscribe(self._client_event, id_filter=self.mac)
        )
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, self.hub.signal_reachable, self._hub_signal
            )
        )
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, self.hub.signal_guests, self._hub_signal
            )
        )
        self._recompute()
        self._announce()

    @callback
    def _client_event(self, event: ItemEvent, mac: str) -> None:
        """The controller sent new data for this client."""
        self._recompute()
        self.async_write_ha_state()
        self._announce()

    @callback
    def _hub_signal(self) -> None:
        """Availability, person links or options changed."""
        self._recompute()
        self.async_write_ha_state()
        self._announce()

    @callback
    def _cancel_pending_timer(self) -> None:
        if self._cancel_timer is not None:
            self._cancel_timer()
            self._cancel_timer = None

    @callback
    def _recompute(self) -> None:
        """Work out home or away and schedule the moment it will turn away."""
        self._cancel_pending_timer()
        client = self.hub.api.clients.get(self.mac)
        connected = False
        if client is not None and self.hub.client_allowed(client.raw):
            now = time.time()
            remaining = guest.seconds_until_away(
                client.raw, now, self.hub.detection_time
            )
            if remaining is not None:
                connected = True
                self._cancel_timer = async_call_later(
                    self.hass, remaining + 1, self._timer_fired
                )
        self._connected = connected

    @callback
    def _timer_fired(self, now: datetime) -> None:
        """The detection time ran out without a new update."""
        self._cancel_timer = None
        self._recompute()
        self.async_write_ha_state()
        self._announce()

    @callback
    def _announce(self) -> None:
        """Tell the guest summary entities when this tracker's state changed."""
        summary = (self._connected, self.is_guest)
        if summary != self._last_summary:
            self._last_summary = summary
            async_dispatcher_send(self.hass, self.hub.signal_summary)

    # ---------------------------------------------------------------- action

    async def async_reconnect_client(self) -> None:
        """Ask the controller to disconnect the client so it reconnects."""
        try:
            await self.hub.api.clients.reconnect(self.mac)
        except AiounifiException as err:
            raise HomeAssistantError(
                f"The controller could not reconnect {self.mac}: {err}"
            ) from err
