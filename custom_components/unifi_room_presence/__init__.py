"""UniFi Room Presence: UniFi Network clients, APs and WLANs for presence."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
    Platform,
)
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryNotReady,
    HomeAssistantError,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.reload import async_integration_yaml_config
from homeassistant.helpers.typing import ConfigType
import voluptuous as vol

from .const import CONF_SITE, DATA_PEOPLE, DOMAIN, PLATFORMS, SERVICE_RELOAD
from .hub import AUTH_ERRORS, CONNECT_ERRORS, Hub, async_create_api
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
CONFIG_SCHEMA = vol.Schema(
    {
        DOMAIN: vol.Schema(
            {
                vol.Optional(CONF_PEOPLE, default=dict): {
                    cv.entity_domain("person"): vol.Any(None, _PERSON_SCHEMA)
                }
            }
        )
    },
    extra=vol.ALLOW_EXTRA,
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Read the per-person configuration and register the reload action."""
    hass.data[DATA_PEOPLE] = parse_people(config.get(DOMAIN))

    async def _reload(call: ServiceCall) -> None:
        conf = await async_integration_yaml_config(hass, DOMAIN)
        if conf is None:
            raise HomeAssistantError(
                "The unifi_room_presence configuration is not valid, see the log."
            )
        hass.data[DATA_PEOPLE] = parse_people(conf.get(DOMAIN))
        async_dispatcher_send(hass, f"{DOMAIN}-config")

    hass.services.async_register(DOMAIN, SERVICE_RELOAD, _reload)
    return True


async def async_setup_entry(
    hass: HomeAssistant, entry: UnifiRoomPresenceConfigEntry
) -> bool:
    """Set up a controller from a config entry."""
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
