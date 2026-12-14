"""Device trackers for the wireless clients of the controller."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import time
from typing import Any

from aiounifi.errors import AiounifiException
from aiounifi.interfaces.api_handlers import ItemEvent

from homeassistant.components.device_tracker import ScannerEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import (
    device_registry as dr,
    entity_platform,
    entity_registry as er,
)
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.util import dt as dt_util

from . import guest, staleness
from .client_entities import client_device_info
from .const import (
    CLIENT_CONNECTED_ATTRIBUTES,
    CLIENT_STATIC_ATTRIBUTES,
    DATA_SETTINGS,
    DOMAIN,
    UNRECORDED_ATTRIBUTES,
)
from .hub import Hub
from .settings import Settings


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
    _attr_has_entity_name = False
    _unrecorded_attributes = UNRECORDED_ATTRIBUTES

    def __init__(self, hub: Hub, mac: str) -> None:
        """Initialize the tracker."""
        self.hub = hub
        self.mac = mac
        self._connected = False
        # Set by the first update that shows the client on 6 GHz and kept until
        # Home Assistant restarts; a tie break for single occupancy rooms.
        self.six_ghz_capable = False
        self._cancel_timer: CALLBACK_TYPE | None = None
        self._last_summary: tuple[bool, bool] | None = None
        # When the controller last reported this client and when its signal and
        # AP last differed (staleness.py). In memory only, for the Room sensor
        # and the staleness attribute.
        self.seen = staleness.ClientSeen()
        self._staleness: str | None = None

        # Home Assistant 2026.12 gives a tracker its own device info and warns
        # when an integration has none. Earlier versions ignore it and use the
        # device made in async_internal_added_to_hass.
        self._attr_device_info = client_device_info(hub, mac)
        raw = hub.client_raw(mac)
        self._attr_name = guest.label(raw, mac) if raw else None

    @property
    def entity_registry_enabled_default(self) -> bool:
        """Follow the "Enable new trackers" and "SSIDs to auto-enable" options.

        The base class enables a tracker only when another integration already
        has a device with the same MAC, which is not what we want.
        """
        return self.hub.enable_new_trackers or self.hub.auto_enables(
            self.hub.client_raw(self.mac).get("essid")
        )

    async def async_internal_added_to_hass(self) -> None:
        """Give an enabled tracker its own device.

        The base class does not let a tracker carry device info. It creates a
        device only when another integration already knows the MAC, and names
        it after the host name. Creating the device first gives every enabled
        tracker one, named after the alias, and linked to the controller.
        """
        dev_reg = dr.async_get(self.hass)
        raw = self.hub.client_raw(self.mac)
        name = guest.label(raw, self.mac) if raw else None
        extra: dict[str, Any] = {"name": name} if name else {}
        device = dev_reg.async_get_or_create(
            config_entry_id=self.hub.entry.entry_id,
            connections={(dr.CONNECTION_NETWORK_MAC, self.mac)},
            via_device=(DOMAIN, self.hub.controller_id),
            **extra,
        )
        await super().async_internal_added_to_hass()
        # The base class names the device from the host name; use the alias.
        current = dev_reg.async_get(device.id)
        if name and current is not None and current.name != name:
            dev_reg.async_update_device(device.id, name=name)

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
        attributes["six_ghz_capable"] = self.six_ghz_capable
        if self._connected:
            self._staleness = self._current_staleness()
            attributes["staleness"] = self._staleness
            # When each last differed: a time stamp changes only then, an age
            # would rewrite the state every second.
            for key, when in (
                ("signal_changed", self.seen.signal_changed),
                ("ap_changed", self.seen.ap_changed),
                ("radio_changed", self.seen.radio_changed),
            ):
                if when is not None:
                    attributes[key] = datetime.fromtimestamp(when, tz=timezone.utc).isoformat()
        else:
            self._staleness = None
        return attributes

    def _current_staleness(self) -> str:
        """Return how stale this client's data is now (staleness.py)."""
        settings = self.hass.data.get(DATA_SETTINGS) or Settings()
        return staleness.status(
            self.seen, time.time(), settings, settings.is_night(dt_util.now().time())
        )

    @callback
    def _check_staleness(self, now: datetime | None = None) -> None:
        """Write the state again when the staleness changed (it depends on time)."""
        if self._connected and self._current_staleness() != self._staleness:
            self.async_write_ha_state()

    # ------------------------------------------------------------- lifecycle

    @callback
    def _forget(self) -> None:
        """Drop this tracker from the hub and re-check the names."""
        self.hub.trackers.pop(self.mac, None)
        if self.hass.is_running:
            self.hub._check_names()

    async def async_added_to_hass(self) -> None:
        """Subscribe to client updates and hub signals."""
        await super().async_added_to_hass()
        self.hub.trackers[self.mac] = self
        self.async_on_remove(self._forget)
        if self.hass.is_running:
            self.hub._check_names()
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
        # After a reload the controller still says when it last saw the client.
        reported = self.hub.client_raw(self.mac).get("last_seen")
        if self._connected and isinstance(reported, (int, float)) and 0 < reported <= time.time():
            self.seen.report = float(reported)
        self.async_on_remove(
            async_track_time_interval(
                self.hass, self._check_staleness, timedelta(seconds=15)
            )
        )
        self._announce()
        self._notify()
        async_dispatcher_send(self.hass, self.hub.signal_tracker_added, self.mac)

    @callback
    def _client_event(self, event: ItemEvent, mac: str) -> None:
        """The controller sent new data for this client."""
        settings = self.hass.data.get(DATA_SETTINGS) or Settings()
        self.seen.observe_raw(
            time.time(), self.hub.client_raw(self.mac), delta=settings.throttle_signal_delta
        )
        self._recompute()
        self.async_write_ha_state()
        self._announce()
        self._notify()

    @callback
    def _hub_signal(self) -> None:
        """Availability, person links or options changed."""
        self._recompute()
        self.async_write_ha_state()
        self._announce()
        self._notify()

    @callback
    def _notify(self) -> None:
        """Tell this client's other entities that the tracker's state changed."""
        async_dispatcher_send(self.hass, self.hub.signal_client(self.mac))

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
                if not self._connected:
                    # Newly connected: everything about it starts as new.
                    self.seen.reset(
                        now,
                        client.raw.get("ap_mac"),
                        client.raw.get("signal"),
                        client.raw.get("radio"),
                    )
                self._cancel_timer = async_call_later(
                    self.hass, remaining + 1, self._timer_fired
                )
        self._connected = connected
        if connected and client is not None and client.raw.get("radio") == "6e":
            self.six_ghz_capable = True

    @callback
    def _timer_fired(self, now: datetime) -> None:
        """The detection time ran out without a new update."""
        self._cancel_timer = None
        self._recompute()
        self.async_write_ha_state()
        self._announce()
        self._notify()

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
