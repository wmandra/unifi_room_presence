"""Image entities: Wi-Fi QR codes of the WLANs."""

from __future__ import annotations

from aiounifi.interfaces.api_handlers import ItemEvent
from aiounifi.models.wlan import wlan_qr_code

from homeassistant.components.image import ImageEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import DOMAIN, MANUFACTURER
from .hub import Hub


def _wlan_has_passphrase(raw: dict) -> bool:
    return bool(raw.get("x_passphrase")) and bool(raw.get("name"))


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create a QR code image for each WLAN that has a passphrase."""
    hub: Hub = entry.runtime_data
    seen: set[str] = set()

    @callback
    def _add(wlan_id: str) -> None:
        wlan = hub.api.wlans.get(wlan_id)
        if wlan is None or wlan_id in seen or not _wlan_has_passphrase(wlan.raw):
            return
        seen.add(wlan_id)
        async_add_entities([WlanQrImage(hub, wlan_id)])

    for wlan_id in list(hub.api.wlans):
        _add(wlan_id)

    @callback
    def _wlan_event(event: ItemEvent, wlan_id: str) -> None:
        _add(wlan_id)

    entry.async_on_unload(
        hub.api.wlans.subscribe(_wlan_event, (ItemEvent.ADDED, ItemEvent.CHANGED))
    )


class WlanQrImage(ImageEntity):
    """QR code to join a WLAN."""

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_translation_key = "wlan_qr_code"
    _attr_content_type = "image/png"

    def __init__(self, hub: Hub, wlan_id: str) -> None:
        """Initialize the image."""
        super().__init__(hub.hass)
        self.hub = hub
        self.wlan_id = wlan_id
        raw = hub.api.wlans[wlan_id].raw
        self._key: tuple[str, str] = (raw.get("name", ""), raw.get("x_passphrase", ""))
        self._cached: bytes | None = None
        self._attr_unique_id = f"{hub.site}-wlan-{wlan_id}-qr"
        # Only the WLANs the controller marks as guest networks start enabled.
        self._attr_entity_registry_enabled_default = bool(raw.get("is_guest"))
        self._attr_image_last_updated = dt_util.utcnow()
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{hub.site}-wlan-{wlan_id}")},
            name=raw.get("name"),
            manufacturer=MANUFACTURER,
            model="WLAN",
            entry_type=DeviceEntryType.SERVICE,
            via_device=(DOMAIN, hub.controller_id),
        )

    async def async_added_to_hass(self) -> None:
        """Follow changes to the WLAN."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self.hub.api.wlans.subscribe(self._wlan_event, id_filter=self.wlan_id)
        )

    @callback
    def _wlan_event(self, event: ItemEvent, wlan_id: str) -> None:
        """Refresh the picture when the name or passphrase changed."""
        wlan = self.hub.api.wlans.get(wlan_id)
        if wlan is None:
            return
        key = (wlan.raw.get("name", ""), wlan.raw.get("x_passphrase", ""))
        if key != self._key:
            self._key = key
            self._cached = None
            self._attr_image_last_updated = dt_util.utcnow()
            self.async_write_ha_state()

    async def async_image(self) -> bytes | None:
        """Return the QR code as a PNG."""
        name, passphrase = self._key
        if not name or not passphrase:
            return None
        if self._cached is None:
            self._cached = await self.hass.async_add_executor_job(
                wlan_qr_code, name, passphrase
            )
        return self._cached
