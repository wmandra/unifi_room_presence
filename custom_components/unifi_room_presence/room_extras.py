"""Room sensors besides People and Occupied: when it last became occupied, and its settings."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from .const import DATA_ROOMS, KIND_ACTIVITY, KIND_LAST_OCCUPIED, KIND_STATUS
from .room_people import RoomEntity
from .rooms import RoomConfig, RoomsConfig, activity_value

STATE_CONFIGURED = "configured"
STATE_DEFAULTS = "defaults"


def room_status(config: RoomConfig | None) -> tuple[str, dict[str, Any]]:
    """Return the state and attributes of a room's Status sensor.

    The state is ``configured`` when the room has any option set, else
    ``defaults``. The attributes are a short summary for diagnosis, not a copy
    of the YAML.
    """
    attributes: dict[str, Any] = {
        "must_be_on": bool(config and config.must_be_on),
        "loiter": bool(config and config.loiter),
        "single_occupancy": bool(config and config.single_occupancy),
        "gated_by": [gate.room for gate in config.gated_by] if config else [],
        "occupancy_sensor": config.occupancy_sensor if config else None,
        "activity_attribute": config.activity_attribute if config else None,
    }
    configured = bool(
        config
        and (
            config.occupancy_sensor
            or config.must_be_on
            or config.loiter
            or config.single_occupancy
            or config.gated_by
            or config.ap_primary
            or config.ap_secondary
            or config.special_purpose
            or config.hints
            or config.activity_attribute
        )
    )
    return (STATE_CONFIGURED if configured else STATE_DEFAULTS), attributes


class LastOccupied(RoomEntity, RestoreEntity, SensorEntity):
    """When the room last became occupied. Kept across restarts.

    "Occupied" is the same reading as the room's Occupied sensor: a person or
    a guest device is placed there, or the room's occupancy sensor is on. The
    time changes on each change from clear to occupied, and is unknown until
    that has happened once (or the room is already occupied when the entity is
    first created, which counts as now).
    """

    kind = KIND_LAST_OCCUPIED
    _attr_translation_key = "last_occupied"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, hub, area: ar.AreaEntry) -> None:
        """Initialize the sensor."""
        super().__init__(hub, area)
        self._since: datetime | None = None
        self._was: bool | None = None

    @property
    def native_value(self) -> datetime | None:
        """Return when the room last became occupied."""
        return self._since

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """No attributes."""
        return {}

    @callback
    def _refresh(self) -> None:
        super()._refresh()
        now_occupied = self.occupied()
        if self._was is False and now_occupied:
            self._since = dt_util.utcnow()
        elif self._was is None and now_occupied and self._since is None:
            self._since = dt_util.utcnow()
        self._was = now_occupied

    async def async_added_to_hass(self) -> None:
        """Restore the last time, then follow the room."""
        last = await self.async_get_last_state()
        if last is not None and last.state not in ("unknown", "unavailable"):
            self._since = dt_util.parse_datetime(last.state)
        await super().async_added_to_hass()
        self.async_write_ha_state()


class RoomStatus(RoomEntity, SensorEntity):
    """How the room is configured; diagnostic and off by default."""

    kind = KIND_STATUS
    _attr_translation_key = "room_status"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False

    def _config(self) -> RoomConfig | None:
        rooms: RoomsConfig = self.hass.data.get(DATA_ROOMS) or RoomsConfig({})
        return rooms.get(self._area_name)

    @property
    def native_value(self) -> str:
        """Return ``configured`` or ``defaults``."""
        return room_status(self._config())[0]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the short summary of the room's options."""
        return room_status(self._config())[1]

    @callback
    def _is_input(self, event_data: Any) -> bool:
        return False  # only the configuration and the area names matter


class RoomActivity(RoomEntity, SensorEntity):
    """What is going on in the room: an attribute of the room's occupancy sensor.

    Only rooms with ``activity_attribute`` in ``rooms:`` get this sensor. The state
    is the value of that attribute on the room's occupancy sensor (for example
    ``Watching TV`` from a ``current_activity`` attribute), as text, and unknown
    while the sensor or the attribute is missing or empty.
    """

    kind = KIND_ACTIVITY
    _attr_translation_key = "room_activity"

    def _config(self) -> RoomConfig | None:
        rooms: RoomsConfig = self.hass.data.get(DATA_ROOMS) or RoomsConfig({})
        return rooms.get(self._area_name)

    @property
    def native_value(self) -> str | None:
        """Return the activity, or None (unknown)."""
        config = self._config()
        sensor = config.occupancy_sensor if config else None
        state = self.hass.states.get(sensor) if sensor else None
        return activity_value(state.attributes if state else None, config.activity_attribute if config else None)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return where the value comes from."""
        config = self._config()
        return {
            "occupancy_sensor": config.occupancy_sensor if config else None,
            "attribute": config.activity_attribute if config else None,
        }

