"""Config flow and options flow for UniFi Room Presence."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
)
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_DETECTION_TIME,
    CONF_AUTO_ENABLE_SSIDS,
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
    DEFAULT_PORT,
    DEFAULT_TRACK_GUESTS,
    DEFAULT_VERIFY_SSL,
    DOMAIN,
)
from .hub import AUTH_ERRORS, CONNECT_ERRORS, async_create_api

_LOGGER = logging.getLogger(__name__)


def _error_for(err: Exception) -> str:
    """Map a connection error to a form error key."""
    if isinstance(err, AUTH_ERRORS):
        return "invalid_auth"
    if isinstance(err, CONNECT_ERRORS):
        return "cannot_connect"
    return "unknown"


class UnifiRoomPresenceConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the config flow."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the flow."""
        self._data: dict[str, Any] = {}
        self._sites: dict[str, Any] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: Any) -> OptionsFlow:
        """Return the options flow."""
        return UnifiRoomPresenceOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the controller address and login."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                api = await async_create_api(
                    self.hass,
                    user_input[CONF_HOST],
                    user_input[CONF_PORT],
                    user_input[CONF_USERNAME],
                    user_input[CONF_PASSWORD],
                    "default",
                    user_input[CONF_VERIFY_SSL],
                )
                await api.sites.update()
            except Exception as err:  # noqa: BLE001
                errors["base"] = _error_for(err)
                if errors["base"] == "unknown":
                    _LOGGER.exception("Unexpected error while connecting")
            else:
                self._data = dict(user_input)
                self._sites = {site_id: site for site_id, site in api.sites.items()}
                if not self._sites:
                    errors["base"] = "no_sites"
                elif len(self._sites) == 1:
                    return await self._create_entry(next(iter(self._sites)))
                else:
                    return await self.async_step_site()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_HOST, default=(user_input or {}).get(CONF_HOST, "")
                    ): str,
                    vol.Required(
                        CONF_USERNAME, default=(user_input or {}).get(CONF_USERNAME, "")
                    ): str,
                    vol.Required(CONF_PASSWORD): str,
                    vol.Required(
                        CONF_PORT, default=(user_input or {}).get(CONF_PORT, DEFAULT_PORT)
                    ): int,
                    vol.Required(
                        CONF_VERIFY_SSL,
                        default=(user_input or {}).get(
                            CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL
                        ),
                    ): bool,
                }
            ),
            errors=errors,
        )

    async def async_step_site(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the site when the controller has more than one."""
        if user_input is not None:
            return await self._create_entry(user_input[CONF_SITE])

        options = {
            site_id: site.description or site.name
            for site_id, site in self._sites.items()
        }
        return self.async_show_form(
            step_id="site",
            data_schema=vol.Schema({vol.Required(CONF_SITE): vol.In(options)}),
        )

    async def _create_entry(self, site_id: str) -> ConfigFlowResult:
        """Create the entry for the chosen site."""
        site = self._sites[site_id]
        await self.async_set_unique_id(site.site_id)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=site.description or site.name,
            data={**self._data, CONF_SITE: site.name},
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start re-authentication."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the login again."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                await async_create_api(
                    self.hass,
                    entry.data[CONF_HOST],
                    entry.data[CONF_PORT],
                    user_input[CONF_USERNAME],
                    user_input[CONF_PASSWORD],
                    entry.data[CONF_SITE],
                    entry.data[CONF_VERIFY_SSL],
                )
            except Exception as err:  # noqa: BLE001
                errors["base"] = _error_for(err)
            else:
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={
                        CONF_USERNAME: user_input[CONF_USERNAME],
                        CONF_PASSWORD: user_input[CONF_PASSWORD],
                    },
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_USERNAME, default=entry.data[CONF_USERNAME]
                    ): str,
                    vol.Required(CONF_PASSWORD): str,
                }
            ),
            errors=errors,
        )


class UnifiRoomPresenceOptionsFlow(OptionsFlow):
    """Handle the options."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show and save the options."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)

        options = self.config_entry.options
        selected = list(options.get(CONF_SSID_FILTER, []))
        auto = list(options.get(CONF_AUTO_ENABLE_SSIDS, []))
        ssids = set(selected) | set(auto)
        hub = getattr(self.config_entry, "runtime_data", None)
        if hub is not None:
            for wlan in hub.api.wlans.values():
                name = wlan.raw.get("name")
                if name:
                    ssids.add(name)

        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_SSID_FILTER, default=selected
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=sorted(ssids),
                        multiple=True,
                        custom_value=True,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(
                    CONF_AUTO_ENABLE_SSIDS, default=auto
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=sorted(ssids),
                        multiple=True,
                        custom_value=True,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(
                    CONF_DETECTION_TIME,
                    default=options.get(CONF_DETECTION_TIME, DEFAULT_DETECTION_TIME),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=10,
                        max=3600,
                        step=1,
                        unit_of_measurement="s",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    CONF_ENABLE_NEW_TRACKERS,
                    default=options.get(
                        CONF_ENABLE_NEW_TRACKERS, DEFAULT_ENABLE_NEW_TRACKERS
                    ),
                ): bool,
                vol.Required(
                    CONF_TRACK_GUESTS,
                    default=options.get(CONF_TRACK_GUESTS, DEFAULT_TRACK_GUESTS),
                ): bool,
                vol.Required(
                    CONF_FOLLOW_GUEST_STATUS,
                    default=options.get(
                        CONF_FOLLOW_GUEST_STATUS, DEFAULT_FOLLOW_GUEST_STATUS
                    ),
                ): bool,
                vol.Required(
                    CONF_GUEST_EXPIRY_DAYS,
                    default=options.get(
                        CONF_GUEST_EXPIRY_DAYS, DEFAULT_GUEST_EXPIRY_DAYS
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1,
                        max=365,
                        step=1,
                        unit_of_measurement="days",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
