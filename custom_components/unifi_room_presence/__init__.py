"""UniFi Room Presence: UniFi Network clients, APs and WLANs for presence."""

from __future__ import annotations

import logging
import time

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
    Platform,
)
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryNotReady,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers import (
    area_registry as ar,
    config_validation as cv,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.reload import async_integration_yaml_config
from homeassistant.helpers.typing import ConfigType
import voluptuous as vol

from . import guest
from .access_points import CONF_ACCESS_POINTS, parse_access_points
from .client_entities import (
    async_reenable_stuck_entities,
    client_device_removable,
    enabled_tracker_macs,
)
from .const import (
    CONF_SITE,
    DATA_ACCESS_POINTS,
    DATA_JUST_LOADED,
    DATA_PEOPLE,
    DATA_RADIO,
    DATA_ROOMS,
    DATA_SETTINGS,
    DATA_SIGHTING_CONFIG,
    DATA_SIGHTINGS,
    DOMAIN,
    PLATFORMS,
    SERVICE_DISABLE_TRACKER,
    SERVICE_ENABLE_TRACKER,
    SERVICE_RELOAD,
    SERVICE_REPORT_SIGHTING,
    SIGNAL_SIGHTING,
)
from .hub import AUTH_ERRORS, CONNECT_ERRORS, Hub, async_create_api
from .radio import (
    BAND_KEYS,
    CONF_DEFAULT,
    CONF_OVERRIDES,
    CONF_RADIO,
    parse_radio,
)
from .rooms import CONF_ROOMS, parse_rooms
from .settings import (
    CONF_SETTINGS,
    SchemaVersionError,
    migrate,
    parse_settings,
    schema_version,
)
from .sightings import (
    CONF_SIGHTINGS,
    HOLD_MAX,
    HOLD_MIN,
    SightingCallError,
    SightingConfigError,
    SightingStore,
    accept,
    parse_sightings,
)
from .people import (
    CONF_ALMOST_NEVER,
    CONF_BEDROOM,
    CONF_NIGHT_AVOID,
    CONF_PEOPLE,
    parse_people,
)

_LOGGER = logging.getLogger(__name__)

type UnifiRoomPresenceConfigEntry = ConfigEntry[Hub]

_PLATFORMS = [Platform(platform) for platform in PLATFORMS]

_ROOMS = vol.All(cv.ensure_list, [cv.string])
_PERSON_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_BEDROOM): cv.string,
        vol.Optional(CONF_ALMOST_NEVER, default=list): _ROOMS,
        vol.Optional(CONF_NIGHT_AVOID, default=list): _ROOMS,
    }
)
_BAND = vol.Schema(
    {
        vol.Optional(CONF_DEFAULT): vol.Any(None, cv.string),
        # Entries are checked in parse_radio: one "area: room" pair each, plus
        # an optional must_be_on.
        vol.Optional(CONF_OVERRIDES, default=list): [dict],
    }
)
def _check_schema_version(block: dict | None) -> dict | None:
    """Fail the load for a schema_version that cannot be used."""
    try:
        schema_version(block)
    except SchemaVersionError as err:
        raise vol.Invalid(str(err)) from err
    return block


def _check_sightings(block: dict | None) -> dict | None:
    """Fail the load, with a message in the log, for a wrong sightings setup."""
    try:
        parse_sightings(block)
    except SightingConfigError as err:
        raise vol.Invalid(str(err)) from err
    return block


CONFIG_SCHEMA = vol.Schema(
    {
        DOMAIN: vol.All(
            vol.Schema(
                {
                    vol.Optional(CONF_PEOPLE, default=dict): {
                        cv.entity_domain("person"): vol.Any(None, _PERSON_SCHEMA)
                    },
                    # The options of rooms and access points, and the settings,
                    # are checked one by one in their parse functions, which
                    # warn about and skip what they cannot use.
                    vol.Optional(CONF_SETTINGS): vol.Any(None, dict),
                    vol.Optional(CONF_ROOMS): vol.Any(
                        None, {cv.string: vol.Any(None, dict)}
                    ),
                    vol.Optional(CONF_ACCESS_POINTS): vol.Any(
                        None, {cv.string: vol.Any(None, dict)}
                    ),
                    vol.Optional(CONF_RADIO): {
                        vol.In(tuple(BAND_KEYS.values())): vol.Any(None, _BAND)
                    },
                    # Checked as a whole, with the rooms, in _check_sightings.
                    vol.Optional(CONF_SIGHTINGS): vol.Any(None, list),
                }
            ),
            _check_sightings,
            _check_schema_version,
        )
    },
    extra=vol.ALLOW_EXTRA,
)

TRACKER_SCHEMA = vol.Schema(
    {vol.Required("mac"): vol.All(cv.ensure_list, [cv.string])}
)

SIGHTING_SCHEMA = vol.Schema(
    {
        vol.Required("person"): cv.entity_domain("person"),
        vol.Required("room"): cv.string,
        vol.Optional("hold"): vol.All(
            vol.Coerce(float), vol.Range(min=HOLD_MIN, max=HOLD_MAX)
        ),
        vol.Optional("confidence"): vol.Coerce(float),
        vol.Optional("basis"): cv.string,
    }
)


@callback
def _load_config(hass: HomeAssistant, block: dict | None) -> None:
    """Store the per-person and radio configuration from the YAML block."""
    block = migrate(block, _LOGGER.warning)
    hass.data[DATA_PEOPLE] = parse_people(block)
    rules = parse_radio(block, _LOGGER.warning)
    hass.data[DATA_RADIO] = rules
    hass.data[DATA_SETTINGS] = parse_settings(block, _LOGGER.warning)
    sightings = parse_sightings(block)
    hass.data[DATA_SIGHTING_CONFIG] = sightings
    rooms = parse_rooms(block, _LOGGER.warning)
    hass.data[DATA_ROOMS] = rooms
    access_points = parse_access_points(block, _LOGGER.warning)
    hass.data[DATA_ACCESS_POINTS] = access_points

    # An entry naming a missing area is ignored when it is used; say so once.
    areas = ar.async_get(hass)
    for band, rule in rules.items():
        for entry in rule.overrides:
            for name in (entry.area, entry.room):
                if areas.async_get_area_by_name(name) is None:
                    _LOGGER.warning(
                        "radio %s: there is no area named %r, so the entry "
                        "%r -> %r is ignored",
                        band,
                        name,
                        entry.area,
                        entry.room,
                    )
            if entry.must_be_on:
                config = rooms.get(entry.room)
                if config is None or not config.occupancy_sensor:
                    _LOGGER.warning(
                        "radio %s: %r needs its occupancy sensor but %r has no "
                        "occupancy_sensor in rooms, so the entry never applies",
                        band,
                        entry.room,
                        entry.room,
                    )

    for source in sightings.sources.values():
        for name in source.rooms:
            if rooms.get(name) is None:
                _LOGGER.warning(
                    "sightings %s: %r is not in rooms, so a call for it is refused",
                    source.name,
                    name,
                )

    for area in access_points:
        if areas.async_get_area_by_name(area) is None:
            _LOGGER.warning(
                "access_points: there is no area named %r, so its entry is ignored",
                area,
            )
    for room in rooms:
        for gate in room.gated_by:
            if rooms.get(gate.room) is None:
                _LOGGER.warning(
                    "rooms %s: gated_by %r is not in rooms, so it has no sensor",
                    room.name,
                    gate.room,
                )


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Read the configuration and register the actions."""
    hass.data[DATA_SIGHTINGS] = SightingStore()
    hass.data[DATA_SIGHTING_CONFIG] = parse_sightings(None)
    _load_config(hass, config.get(DOMAIN))
    hass.data[DATA_JUST_LOADED] = True

    async def _reload(call: ServiceCall) -> None:
        conf = await async_integration_yaml_config(hass, DOMAIN)
        if conf is None:
            raise HomeAssistantError(
                "The unifi_room_presence configuration is not valid, see the log."
            )
        _load_config(hass, conf.get(DOMAIN))
        async_dispatcher_send(hass, f"{DOMAIN}-config")

    @callback
    def _announce_sighting(*_: object) -> None:
        async_dispatcher_send(hass, SIGNAL_SIGHTING)

    async def _report_sighting(call: ServiceCall) -> None:
        person = call.data["person"]
        if person.lower() not in hass.data[DATA_PEOPLE]:
            raise ServiceValidationError(
                f"{person} is not in the people section of the "
                f"{DOMAIN} configuration"
            )
        room = hass.data[DATA_ROOMS].get(call.data["room"])
        if room is None:
            raise ServiceValidationError(
                f"{call.data['room']!r} is not in the rooms section of the "
                f"{DOMAIN} configuration"
            )
        try:
            sighting = accept(
                hass.data[DATA_SIGHTING_CONFIG],
                basis=call.data.get("basis"),
                room=room.name,
                confidence=call.data.get("confidence"),
                hold=call.data.get("hold"),
                now=time.time(),
            )
        except SightingCallError as err:
            raise ServiceValidationError(str(err)) from err
        if sighting is None:
            return  # a confidence of 0, or a hint below its threshold
        hass.data[DATA_SIGHTINGS].report(person, sighting)
        _announce_sighting()
        # The room sensors have to notice when the sighting runs out.
        async_call_later(
            hass, sighting.expires_at - sighting.set_at + 0.5, _announce_sighting
        )

    def _set_trackers(call: ServiceCall, enable: bool) -> None:
        """Enable or disable the trackers of the given MACs, as the entity settings do."""
        macs = []
        for text in call.data["mac"]:
            mac = guest.normalize_mac(text)
            if mac is None:
                raise ServiceValidationError(f"{text!r} is not a MAC address")
            macs.append(mac)
        registry = er.async_get(hass)
        found = {}
        for reg in registry.entities.values():
            if reg.domain == "device_tracker" and reg.platform == DOMAIN:
                mac = guest.mac_from_unique_id(reg.unique_id)
                if mac is not None:
                    found[mac.lower()] = reg
        missing = [mac for mac in macs if mac not in found]
        if missing:
            raise ServiceValidationError(
                f"No tracker for {', '.join(missing)}: a tracker exists once the client has "
                "connected (turn on Enable new trackers, or enable it by hand the first time)"
            )
        reload_entries: set[str] = set()
        for mac in macs:
            reg = found[mac]
            if enable and reg.disabled_by is not None:
                registry.async_update_entity(reg.entity_id, disabled_by=None)
                if reg.config_entry_id:
                    reload_entries.add(reg.config_entry_id)
            elif not enable and reg.disabled_by is None:
                registry.async_update_entity(
                    reg.entity_id, disabled_by=er.RegistryEntryDisabler.USER
                )
        # Enabling an entity does not load it by itself: reload the entry, as the
        # entity settings do after a few seconds, so the tracker and the entities
        # that hang off its device are created.
        for entry_id in reload_entries:
            hass.config_entries.async_schedule_reload(entry_id)

    async def _enable_tracker(call: ServiceCall) -> None:
        _set_trackers(call, True)

    async def _disable_tracker(call: ServiceCall) -> None:
        _set_trackers(call, False)

    hass.services.async_register(DOMAIN, SERVICE_RELOAD, _reload)
    hass.services.async_register(
        DOMAIN, SERVICE_ENABLE_TRACKER, _enable_tracker, schema=TRACKER_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_DISABLE_TRACKER, _disable_tracker, schema=TRACKER_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_REPORT_SIGHTING, _report_sighting, schema=SIGHTING_SCHEMA
    )
    return True


async def _async_start_fresh(hass: HomeAssistant) -> None:
    """Read the YAML block again and forget what was held in memory.

    Reloading the integration from the UI has to behave like a start of Home
    Assistant: the configuration is read from the file again and the sightings
    are dropped (the per-client timestamps and rooms live in the Hub and the
    entities, which are new). The first setup after ``async_setup`` has just
    done this, so it is skipped. An invalid file keeps the configuration that
    is loaded and is reported in the log.
    """
    if hass.data.pop(DATA_JUST_LOADED, False):
        return
    hass.data[DATA_SIGHTINGS] = SightingStore()
    try:
        conf = await async_integration_yaml_config(hass, DOMAIN)
    except HomeAssistantError as err:
        _LOGGER.error("Keeping the loaded configuration: %s", err)
        return
    if conf is None:
        _LOGGER.error(
            "The %s configuration is not valid, keeping the loaded one", DOMAIN
        )
        return
    _load_config(hass, conf.get(DOMAIN))


async def async_setup_entry(
    hass: HomeAssistant, entry: UnifiRoomPresenceConfigEntry
) -> bool:
    """Set up a controller from a config entry."""
    await _async_start_fresh(hass)
    try:
        api = await async_create_api(
            hass,
            entry.data[CONF_HOST],
            entry.data[CONF_PORT],
            entry.data[CONF_USERNAME],
            entry.data[CONF_PASSWORD],
            entry.data[CONF_SITE],
            entry.data[CONF_VERIFY_SSL],
        )
    except AUTH_ERRORS as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except CONNECT_ERRORS as err:
        raise ConfigEntryNotReady(str(err)) from err

    hub = Hub(hass, entry, api)
    await hub.async_start()
    entry.runtime_data = hub

    # Before the platforms load, so a tracker and its sensors that were left
    # "disabled by device" are enabled in this setup.
    async_reenable_stuck_entities(hass, entry)

    await hass.config_entries.async_forward_entry_setups(entry, _PLATFORMS)

    hub.start_background()
    entry.async_on_unload(hub.async_stop)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: UnifiRoomPresenceConfigEntry
) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, _PLATFORMS)


async def _async_options_updated(
    hass: HomeAssistant, entry: UnifiRoomPresenceConfigEntry
) -> None:
    """Reload when the options change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: ConfigEntry, device: dr.DeviceEntry
) -> bool:
    """Let the user delete a WLAN the integration does not want, a client without an enabled tracker, or an access point the controller no longer lists."""
    from .hub_extras import ap_device_removable  # noqa: PLC0415
    from .image import wlan_device_removable  # noqa: PLC0415

    hub = getattr(entry, "runtime_data", None)
    if hub is None:
        return False
    return (
        wlan_device_removable(hub, device)
        or ap_device_removable(hub, device)
        or client_device_removable(device, enabled_tracker_macs(hass, entry))
    )
