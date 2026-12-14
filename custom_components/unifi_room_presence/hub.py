"""Controller connection, data refresh and shared state."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import contextlib
from datetime import datetime, timedelta
import logging
import ssl
import time
from typing import Any

import aiohttp
import aiounifi
from aiounifi.errors import (
    AiounifiException,
    AuthenticationRateLimitError,
    Forbidden,
    LoginRequired,
    RequestError,
    ResponseError,
    TwoFaTokenRequired,
    Unauthorized,
)
from aiounifi.interfaces.api_handlers import ItemEvent
from aiounifi.models.configuration import Configuration

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    TrackStates,
    async_track_state_change_filtered,
    async_track_time_interval,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util.ssl import get_default_context

from . import guest
from .const import (
    CONF_AUTO_ENABLE_SSIDS,
    CONF_DETECTION_TIME,
    CONF_ENABLE_NEW_TRACKERS,
    CONF_FOLLOW_GUEST_STATUS,
    CONF_GUEST_EXPIRY_DAYS,
    CONF_SITE,
    CONF_SSID_FILTER,
    CONF_TRACK_GUESTS,
    DEFAULT_DETECTION_TIME,
    DEFAULT_ENABLE_NEW_TRACKERS,
    DEFAULT_FOLLOW_GUEST_STATUS,
    DEFAULT_GUEST_EXPIRY_DAYS,
    DATA_SETTINGS,
    DEFAULT_TRACK_GUESTS,
    DOMAIN,
    MANUFACTURER,
    RETRY_MAX,
    RETRY_MIN,
)
from .settings import Settings

_LOGGER = logging.getLogger(__name__)

AUTH_ERRORS = (
    Unauthorized,
    LoginRequired,
    Forbidden,
    AuthenticationRateLimitError,
    TwoFaTokenRequired,
)
CONNECT_ERRORS = (
    RequestError,
    ResponseError,
    aiohttp.ClientError,
    TimeoutError,
    OSError,
)
# Everything the websocket loop treats as "try again later".
RETRY_ERRORS = (AiounifiException, aiohttp.ClientError, TimeoutError, OSError)


async def async_create_api(
    hass: HomeAssistant,
    host: str,
    port: int,
    username: str,
    password: str,
    site: str,
    verify_ssl: bool,
) -> aiounifi.Controller:
    """Create a controller object and log in."""
    session = async_create_clientsession(
        hass, verify_ssl=verify_ssl, cookie_jar=aiohttp.CookieJar(unsafe=True)
    )
    ssl_context: ssl.SSLContext | bool = get_default_context() if verify_ssl else False
    config = Configuration(
        session,
        host,
        username=username,
        password=password,
        port=port,
        site=site,
        ssl_context=ssl_context,
    )
    api = aiounifi.Controller(config)
    await api.login()
    return api


class Hub:
    """Holds the controller connection and the state shared by the platforms."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, api: aiounifi.Controller
    ) -> None:
        """Initialize the hub."""
        self.hass = hass
        self.entry = entry
        self.api = api
        self.site: str = entry.data[CONF_SITE]
        self.controller_id: str = entry.unique_id or entry.entry_id
        self.available = False
        # Tracker entity IDs that a person entity uses.
        self.linked: set[str] = set()
        # Enabled tracker entities, by MAC.
        self.trackers: dict[str, Any] = {}
        # MACs a tracker entity has been created for in this session.
        self.seen_macs: set[str] = set()
        # The SSID each client was last seen on: the controller does not say
        # for a client that is away. Kept across restarts.
        self.last_ssid: dict[str, str] = {}
        self._ssid_store: Store[dict[str, str]] = Store(
            hass, 1, f"{DOMAIN}.last_ssid.{entry.entry_id}"
        )
        self._task: asyncio.Task | None = None
        self._unsubs: list[Callable[[], None]] = []
        self._person_listener: Any = None
        # Tracker mistakes already reported, so each is logged once.
        self._tracker_warned: set[str] = set()

    # ------------------------------------------------------------------ names

    @property
    def signal_reachable(self) -> str:
        """Dispatcher signal: controller availability changed."""
        return f"{DOMAIN}-reachable-{self.entry.entry_id}"

    @property
    def signal_guests(self) -> str:
        """Dispatcher signal: guest rules inputs changed (person links, options)."""
        return f"{DOMAIN}-guests-{self.entry.entry_id}"

    def signal_client(self, mac: str) -> str:
        """Dispatcher signal: a tracker wrote new state (argument: nothing)."""
        return f"{DOMAIN}-client-{self.entry.entry_id}-{mac}"

    @property
    def signal_config(self) -> str:
        """Dispatcher signal: the per-person configuration was reloaded."""
        return f"{DOMAIN}-config"

    @property
    def signal_tracker_added(self) -> str:
        """Dispatcher signal: an enabled tracker was added (argument: its MAC)."""
        return f"{DOMAIN}-tracker-added-{self.entry.entry_id}"

    @property
    def signal_summary(self) -> str:
        """Dispatcher signal: a tracker's home or guest state changed."""
        return f"{DOMAIN}-summary-{self.entry.entry_id}"

    # ---------------------------------------------------------------- options

    @property
    def ssid_filter(self) -> list[str]:
        """SSIDs to track; empty means all."""
        return list(self.entry.options.get(CONF_SSID_FILTER, []))

    @property
    def auto_enable_ssids(self) -> list[str]:
        """SSIDs whose new trackers start enabled."""
        return list(self.entry.options.get(CONF_AUTO_ENABLE_SSIDS, []))

    def auto_enables(self, ssid: Any) -> bool:
        """Return True if new trackers of clients on ``ssid`` start enabled."""
        return bool(ssid) and ssid in self.auto_enable_ssids

    @property
    def detection_time(self) -> int:
        """Seconds without activity before a client counts as away."""
        return int(self.entry.options.get(CONF_DETECTION_TIME, DEFAULT_DETECTION_TIME))

    @property
    def enable_new_trackers(self) -> bool:
        """Whether newly discovered trackers start enabled."""
        return bool(
            self.entry.options.get(
                CONF_ENABLE_NEW_TRACKERS, DEFAULT_ENABLE_NEW_TRACKERS
            )
        )

    @property
    def track_guests(self) -> bool:
        """Whether clients the controller flags as guests get trackers."""
        return bool(self.entry.options.get(CONF_TRACK_GUESTS, DEFAULT_TRACK_GUESTS))

    @property
    def follow_guest_status(self) -> bool:
        """Whether the controller's guest flags override a person link."""
        return bool(
            self.entry.options.get(
                CONF_FOLLOW_GUEST_STATUS, DEFAULT_FOLLOW_GUEST_STATUS
            )
        )

    @property
    def guest_expiry_days(self) -> int:
        """Days unseen before a guest tracker is removed."""
        return int(
            self.entry.options.get(CONF_GUEST_EXPIRY_DAYS, DEFAULT_GUEST_EXPIRY_DAYS)
        )

    # ------------------------------------------------------------------ start

    async def async_refresh(self) -> None:
        """Fetch the data the integration uses."""
        await asyncio.gather(
            self.api.clients.update(),
            self.api.clients_all.update(),
            self.api.devices.update(),
            self.api.wlans.update(),
        )

    async def async_start(self) -> None:
        """Load the first data and register the devices that always exist."""
        try:
            await self.async_refresh()
        except AUTH_ERRORS as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except CONNECT_ERRORS as err:
            raise ConfigEntryNotReady(str(err)) from err

        stored = await self._ssid_store.async_load()
        if isinstance(stored, dict):
            self.last_ssid = {str(k): str(v) for k, v in stored.items() if v}
        for client in self.api.clients.values():
            self._note_ssid(client.raw)
        self._unsubs.append(
            self.api.clients.subscribe(
                self._on_client_event, (ItemEvent.ADDED, ItemEvent.CHANGED)
            )
        )
        self._register_controller_device()
        for device in self.api.devices.values():
            self._register_access_point(device)
        self._unsubs.append(
            self.api.devices.subscribe(
                self._on_device_event, (ItemEvent.ADDED, ItemEvent.CHANGED)
            )
        )
        self._person_listener = async_track_state_change_filtered(
            self.hass,
            TrackStates(all_states=False, entities=set(), domains={"person"}),
            self._on_person_state,
        )
        self._refresh_linked()
        self.available = True

    @callback
    def start_background(self) -> None:
        """Start the websocket loop and the guest expiry check."""
        self._task = self.entry.async_create_background_task(
            self.hass, self._websocket_loop(), f"{DOMAIN} websocket"
        )
        self._unsubs.append(
            async_track_time_interval(
                self.hass, self._async_expire_guests, timedelta(hours=24)
            )
        )
        # The first expiry check waits until Home Assistant has started, so the
        # person entities exist and the trackers they use are known. Otherwise
        # a person's tracker could be taken for a guest's and removed.
        unsub = async_at_started(self.hass, self._async_expire_after_start)
        if unsub is not None:
            self._unsubs.append(unsub)

    async def async_stop(self) -> None:
        """Stop background work."""
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._person_listener is not None:
            self._person_listener.async_remove()
            self._person_listener = None

    # -------------------------------------------------------------- websocket

    async def _websocket_loop(self) -> None:
        """Keep the websocket connected, with backoff, and refresh after a gap."""
        delay = RETRY_MIN
        first = True
        while True:
            started = 0.0
            try:
                if not first:
                    await self.api.login()
                    await self.async_refresh()
                first = False
                self._set_available(True)
                started = time.monotonic()
                await self.api.start_websocket()
                _LOGGER.debug("Websocket closed by the controller")
            except asyncio.CancelledError:
                raise
            except RETRY_ERRORS as err:
                _LOGGER.warning("Lost the connection to the controller: %s", err)
            self._set_available(False)
            if started and time.monotonic() - started > 60:
                delay = RETRY_MIN
            await asyncio.sleep(delay)
            delay = min(delay * 2, RETRY_MAX)

    def _set_available(self, available: bool) -> None:
        """Record controller availability and tell the entities."""
        if available == self.available:
            return
        self.available = available
        async_dispatcher_send(self.hass, self.signal_reachable)

    # ---------------------------------------------------------------- devices

    def _register_controller_device(self) -> None:
        """Create the device that everything else hangs off."""
        dr.async_get(self.hass).async_get_or_create(
            config_entry_id=self.entry.entry_id,
            identifiers={(DOMAIN, self.controller_id)},
            name=f"UniFi {self.entry.title}",
            manufacturer=MANUFACTURER,
            model="UniFi Network",
            entry_type=dr.DeviceEntryType.SERVICE,
        )

    def _register_access_point(self, device: Any) -> None:
        """Create or update the device of an access point."""
        raw = device.raw
        mac = raw.get("mac")
        if raw.get("type") != "uap" or not mac:
            return
        dr.async_get(self.hass).async_get_or_create(
            config_entry_id=self.entry.entry_id,
            connections={(dr.CONNECTION_NETWORK_MAC, mac)},
            identifiers={(DOMAIN, mac)},
            manufacturer=MANUFACTURER,
            model=raw.get("model"),
            name=raw.get("name") or raw.get("model") or mac,
            sw_version=raw.get("version"),
            via_device=(DOMAIN, self.controller_id),
        )

    @callback
    def _on_client_event(self, event: ItemEvent, mac: str) -> None:
        """Remember the SSID a client is on."""
        client = self.api.clients.get(mac)
        if client is not None:
            self._note_ssid(client.raw)

    @callback
    def _note_ssid(self, raw: dict[str, Any]) -> None:
        """Record the SSID of a connected wireless client, save when it changed."""
        mac, ssid = raw.get("mac"), raw.get("essid")
        if not mac or not ssid or self.last_ssid.get(mac) == ssid:
            return
        self.last_ssid[mac] = ssid
        self._ssid_store.async_delay_save(lambda: dict(self.last_ssid), 30)

    @callback
    def _on_device_event(self, event: ItemEvent, obj_id: str) -> None:
        """Keep the access point devices current."""
        device = self.api.devices.get(obj_id)
        if device is not None:
            self._register_access_point(device)

    # ----------------------------------------------------------------- guests

    @callback
    def _on_person_state(self, event: Any) -> None:
        """A person entity changed; re-read which trackers are in use."""
        self._refresh_linked()

    @callback
    def _refresh_linked(self) -> None:
        """Rebuild the set of tracker entity IDs that a person uses."""
        linked = guest.linked_trackers(
            state.attributes.get("device_trackers")
            for state in self.hass.states.async_all("person")
        )
        if linked != self.linked:
            self.linked = linked
            async_dispatcher_send(self.hass, self.signal_guests)
        if self.hass.is_running:
            self._check_trackers()

    @callback
    def _check_trackers(self) -> None:
        """Warn once about a tracker on two people, or on nobody and no guest."""
        persons = {
            state.entity_id: state.attributes.get("device_trackers") or []
            for state in self.hass.states.async_all("person")
        }
        trackers = {
            tracker.entity_id: guest.flagged_guest(self.client_raw(mac))
            for mac, tracker in self.trackers.items()
            if tracker.entity_id
        }
        duplicates, orphans = guest.tracker_problems(persons, trackers)
        current: dict[str, str] = {}
        for tracker, people in duplicates.items():
            current[f"duplicate {tracker}"] = (
                f"{tracker} is listed on more than one person ({', '.join(people)}); "
                "a tracker should belong to one person"
            )
        for tracker in orphans:
            current[f"orphan {tracker}"] = (
                f"{tracker} is enabled but no person lists it and the controller does "
                "not flag it as a guest, so it counts as a guest device; add it to a "
                "person or disable it"
            )
        for key, message in current.items():
            if key not in self._tracker_warned:
                _LOGGER.warning(message)
        # A mistake that was fixed is forgotten, so it is reported again if it returns.
        self._tracker_warned = set(current)

    def person_for(self, tracker_entity_id: str | None) -> str | None:
        """Return the person entity that lists the tracker, if any."""
        if not tracker_entity_id:
            return None
        for state in self.hass.states.async_all("person"):
            trackers = state.attributes.get("device_trackers") or []
            if tracker_entity_id in trackers:
                return state.entity_id
        return None

    def client_raw(self, mac: str) -> dict[str, Any]:
        """Return the controller's data for a client, active or known."""
        active = self.api.clients.get(mac)
        known = self.api.clients_all.get(mac)
        merged: dict[str, Any] = dict(known.raw) if known is not None else {}
        if active is not None:
            # The active list wins, but a missing or empty value (the alias
            # is often absent there) falls back to what the controller knows.
            for key, value in active.raw.items():
                if value not in (None, "") or key not in merged:
                    merged[key] = value
        return merged

    def client_allowed(self, raw: dict[str, Any]) -> bool:
        """Return True if a client passes the SSID and guest filters."""
        return guest.client_allowed(raw, self.ssid_filter, self.track_guests)

    def is_guest(self, entity_id: str | None, mac: str) -> bool:
        """Apply the guest rules to a tracker."""
        return guest.is_guest(
            flagged=guest.flagged_guest(self.client_raw(mac)),
            linked=bool(entity_id) and entity_id in self.linked,
            follow_status=self.follow_guest_status,
        )

    async def _async_expire_after_start(self, hass: HomeAssistant) -> None:
        """Run the first guest expiry check once Home Assistant has started."""
        await self._async_expire_guests(None)
        self._check_trackers()

    def _auto_enable_expiry_days(self) -> int:
        """Days unseen before a guest on an auto-enabled SSID goes (the setting)."""
        settings = self.hass.data.get(DATA_SETTINGS) or Settings()
        return settings.auto_enable_expiry_days

    async def _async_expire_guests(self, now: datetime | None) -> None:
        """Remove guest trackers that have not been seen for a while."""
        entity_registry = er.async_get(self.hass)
        device_registry = dr.async_get(self.hass)
        current = time.time()
        for reg in er.async_entries_for_config_entry(
            entity_registry, self.entry.entry_id
        ):
            if reg.domain != "device_tracker" or reg.platform != DOMAIN:
                continue
            mac = guest.mac_from_unique_id(reg.unique_id)
            if mac is None:
                continue
            active = self.api.clients.get(mac)
            if active is not None and guest.within_detection(
                active.raw, current, self.detection_time
            ):
                continue
            known = self.api.clients_all.get(mac)
            if known is None:
                continue
            if not self.is_guest(reg.entity_id, mac):
                continue
            last_seen = known.raw.get("last_seen")
            if not guest.guest_expired(
                last_seen, current, self.guest_expiry_days
            ) and not guest.auto_enable_expired(
                self.last_ssid.get(mac),
                self.auto_enable_ssids,
                last_seen,
                current,
                self._auto_enable_expiry_days(),
            ):
                continue
            _LOGGER.debug("Removing guest tracker %s (unseen)", reg.entity_id)
            device_id = reg.device_id
            entity_registry.async_remove(reg.entity_id)
            self.seen_macs.discard(mac)
            if self.last_ssid.pop(mac, None) is not None:
                self._ssid_store.async_delay_save(lambda: dict(self.last_ssid), 30)
            if device_id:
                # The room, distance and correction entities go with it.
                for other in er.async_entries_for_device(
                    entity_registry, device_id, include_disabled_entities=True
                ):
                    if other.config_entry_id == self.entry.entry_id:
                        entity_registry.async_remove(other.entity_id)
            if device_id and not er.async_entries_for_device(
                entity_registry, device_id, include_disabled_entities=True
            ):
                device = device_registry.async_get(device_id)
                if device is not None and device.config_entries == {
                    self.entry.entry_id
                }:
                    device_registry.async_remove_device(device_id)
