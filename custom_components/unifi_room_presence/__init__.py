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
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady

from .const import CONF_SITE, PLATFORMS
from .hub import AUTH_ERRORS, CONNECT_ERRORS, Hub, async_create_api

_LOGGER = logging.getLogger(__name__)

type UnifiRoomPresenceConfigEntry = ConfigEntry[Hub]

_PLATFORMS = [Platform(platform) for platform in PLATFORMS]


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
