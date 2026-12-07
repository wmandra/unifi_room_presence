"""Numbers: calibration for the room and distance estimates."""

from __future__ import annotations

from homeassistant.components.number import NumberMode, RestoreNumber
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from aiounifi.interfaces.api_handlers import ItemEvent

from .client_entities import async_setup_client_entities, client_device_info
from .const import (
    DEFAULT_PATH_LOSS_EXPONENT,
    DEFAULT_REFERENCE_SIGNAL,
    DOMAIN,
    KIND_SIGNAL_CORRECTION,
)
from .hub import Hub


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the calibration numbers."""
    hub: Hub = entry.runtime_data

    async_setup_client_entities(
        hass,
        entry,
        hub,
        "number",
        async_add_entities,
        lambda hub, mac: [ClientSignalCorrection(hub, mac)],
    )

    known: set[str] = set()

    @callback
    def _add_access_points(*_: object) -> None:
        new = []
        for device in hub.api.devices.values():
            mac = device.raw.get("mac")
            if device.raw.get("type") != "uap" or not mac or mac in known:
                continue
            known.add(mac)
            new.append(ApReferenceSignal(mac))
            new.append(ApPathLossExponent(mac))
        if new:
            async_add_entities(new)

    _add_access_points()
    entry.async_on_unload(
        hub.api.devices.subscribe(_add_access_points, ItemEvent.ADDED)
    )


class _Setting(RestoreNumber):
    """A number the user sets that keeps its value across restarts."""

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _default: float = 0.0

    def __init__(self) -> None:
        self._value = self._default

    @property
    def available(self) -> bool:
        """Never unavailable."""
        return True

    @property
    def native_value(self) -> float:
        """Return the value."""
        return self._value

    async def async_added_to_hass(self) -> None:
        """Restore the last value."""
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last is not None and last.native_value is not None:
            self._value = last.native_value

    async def async_set_native_value(self, value: float) -> None:
        """Set the value."""
        self._value = value
        self.async_write_ha_state()


class ClientSignalCorrection(_Setting):
    """Correction for this device's radio, in dB (some phones read stronger)."""

    _attr_translation_key = "signal_correction"
    _attr_native_unit_of_measurement = "dB"
    _attr_native_min_value = -30
    _attr_native_max_value = 30
    _attr_native_step = 1
    _default = 0.0

    def __init__(self, hub: Hub, mac: str) -> None:
        """Initialize the number."""
        super().__init__()
        self._attr_unique_id = f"{mac}-{KIND_SIGNAL_CORRECTION}"
        self._attr_device_info = client_device_info(hub, mac)


class ApReferenceSignal(_Setting):
    """Signal strength measured one metre from the access point."""

    _attr_translation_key = "reference_signal"
    _attr_native_unit_of_measurement = "dBm"
    _attr_native_min_value = -90
    _attr_native_max_value = -10
    _attr_native_step = 1
    _default = DEFAULT_REFERENCE_SIGNAL

    def __init__(self, mac: str) -> None:
        """Initialize the number."""
        super().__init__()
        self._attr_unique_id = f"{mac}-reference-signal"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, mac)})


class ApPathLossExponent(_Setting):
    """How quickly the signal falls off with distance (about 2 in the open, 3 or more indoors)."""

    _attr_translation_key = "path_loss_exponent"
    _attr_native_min_value = 1.0
    _attr_native_max_value = 6.0
    _attr_native_step = 0.1
    _default = DEFAULT_PATH_LOSS_EXPONENT

    def __init__(self, mac: str) -> None:
        """Initialize the number."""
        super().__init__()
        self._attr_unique_id = f"{mac}-path-loss-exponent"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, mac)})
