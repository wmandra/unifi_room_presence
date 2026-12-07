"""Sensors: the guest summary, and the room and distance of a client."""

from __future__ import annotations

import time
from datetime import timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_STATE_CHANGED, UnitOfLength
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .client_entities import async_setup_client_entities, client_device_info
from .const import (
    DATA_ACCESS_POINTS,
    DATA_PEOPLE,
    DATA_RADIO,
    DATA_ROOMS,
    DATA_SETTINGS,
    DATA_SIGHTINGS,
    DEFAULT_PATH_LOSS_EXPONENT,
    DEFAULT_REFERENCE_SIGNAL,
    DOMAIN,
    KIND_DISTANCE,
    KIND_PEOPLE,
    KIND_ROOM,
    KIND_SIGNAL_CORRECTION,
    MANUFACTURER,
    SIGNAL_SIGHTING,
)
from .distance import Distance, estimate
from .hub import Hub
from .finder import Context, Occupant, place
from .occupants import Observation, occupants, winners
from .people import PersonConfig
from .radio import radio_room
from .rooms import RoomsConfig
from .settings import Settings
from .room import RoomResult, find_room


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors."""
    hub: Hub = entry.runtime_data
    if hub.track_guests:
        async_add_entities([GuestDevices(hub)])
    async_setup_client_entities(
        hass,
        entry,
        hub,
        "sensor",
        async_add_entities,
        lambda hub, mac: [ClientRoom(hub, mac), ClientDistance(hub, mac)],
    )
    _async_setup_room_people(hass, entry, hub, async_add_entities)


def _room_unique_id(area_id: str) -> str:
    return f"room-{area_id}-{KIND_PEOPLE}"


def _person_observations(hass: HomeAssistant) -> list[Observation]:
    """Return the Room sensor reading of every tracker of this integration, per person."""
    registry = er.async_get(hass)
    found: list[Observation] = []
    for person in hass.states.async_all("person"):
        for tracker_id in person.attributes.get("device_trackers") or []:
            tracker = registry.async_get(tracker_id)
            if tracker is None or tracker.platform != DOMAIN or not tracker.device_id:
                continue
            for reg in er.async_entries_for_device(registry, tracker.device_id):
                if not (
                    reg.domain == "sensor"
                    and reg.platform == DOMAIN
                    and reg.unique_id.endswith(f"-{KIND_ROOM}")
                ):
                    continue
                state = hass.states.get(reg.entity_id)
                if state is None or state.state in ("unknown", "unavailable"):
                    continue
                found.append(
                    Observation(
                        person.entity_id,
                        state.state,
                        int(state.attributes.get("confidence") or 0),
                        state.last_updated.timestamp(),
                        tracker_id,
                    )
                )
    return found


@callback
def _async_setup_room_people(
    hass: HomeAssistant,
    entry: ConfigEntry,
    hub: Hub,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Give each configured room that is an Area a device with a People sensor.

    Follows the configuration (after a reload) and the areas: a room appears
    when its area exists, and goes when it is no longer configured.
    """
    added: set[str] = set()

    @callback
    def _sync(*_: Any) -> None:
        areas = ar.async_get(hass)
        rooms: RoomsConfig = hass.data.get(DATA_ROOMS) or RoomsConfig({})
        wanted = {}
        for room in rooms:
            area = areas.async_get_area_by_name(room.name)
            if area is not None:
                wanted[area.id] = area

        registry = er.async_get(hass)
        devices = dr.async_get(hass)
        for reg in er.async_entries_for_config_entry(registry, entry.entry_id):
            if reg.domain != "sensor" or not reg.unique_id.startswith("room-"):
                continue
            if not reg.unique_id.endswith(f"-{KIND_PEOPLE}"):
                continue
            area_id = reg.unique_id[len("room-") : -len(f"-{KIND_PEOPLE}")]
            if area_id in wanted:
                continue
            added.discard(area_id)
            registry.async_remove(reg.entity_id)
            if reg.device_id and not er.async_entries_for_device(
                registry, reg.device_id
            ):
                devices.async_remove_device(reg.device_id)

        new = [
            RoomPeople(hub, area) for area_id, area in wanted.items()
            if area_id not in added
        ]
        added.update(entity.area_id for entity in new)
        if new:
            async_add_entities(new)

    _sync()
    entry.async_on_unload(
        async_dispatcher_connect(hass, hub.signal_config, _sync)
    )
    entry.async_on_unload(
        hass.bus.async_listen(ar.EVENT_AREA_REGISTRY_UPDATED, _sync)
    )


class GuestDevices(SensorEntity):
    """Number of guest devices that are home."""

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_translation_key = "guest_devices"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, hub: Hub) -> None:
        """Initialize the sensor."""
        self.hub = hub
        self._attr_unique_id = f"{hub.site}-guest-devices"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, hub.controller_id)})

    @property
    def available(self) -> bool:
        """Never unavailable: it reports the state of the integration."""
        return True

    def _guests(self) -> list[str]:
        return sorted(
            tracker.display_name
            for tracker in self.hub.trackers.values()
            if tracker.is_connected and tracker.is_guest
        )

    @property
    def native_value(self) -> int:
        """Return the number of guest devices at home."""
        return len(self._guests())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the names of the guest devices at home."""
        return {"devices": self._guests()}

    async def async_added_to_hass(self) -> None:
        """Follow the trackers."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, self.hub.signal_summary, self._update
            )
        )

    @callback
    def _update(self) -> None:
        self.async_write_ha_state()


class _ClientLookup:
    """Finds a client's tracker and its access point, for the sensors on its device."""

    hub: Hub
    mac: str
    hass: HomeAssistant
    registry_entry: er.RegistryEntry | None

    def _tracker_entity_id(self) -> str | None:
        """Return the entity ID of the device_tracker on this sensor's device."""
        if self.registry_entry is None or not self.registry_entry.device_id:
            return None
        registry = er.async_get(self.hass)
        for reg in er.async_entries_for_device(
            registry, self.registry_entry.device_id
        ):
            if reg.domain == "device_tracker" and reg.platform == DOMAIN:
                return reg.entity_id
        return None

    def _find_ap(self, ap_mac: str) -> tuple[str, str | None] | None:
        """Return the name and area name of this integration's AP device."""
        device = dr.async_get(self.hass).async_get_device(
            identifiers={(DOMAIN, ap_mac)}
        )
        if device is None or self.hub.entry.entry_id not in device.config_entries:
            return None
        area_name = None
        if device.area_id:
            area = ar.async_get(self.hass).async_get_area(device.area_id)
            area_name = area.name if area else None
        return (device.name_by_user or device.name or ap_mac, area_name)


class ClientRoom(_ClientLookup, SensorEntity):
    """The room a client is in, for now the area of the access point it is on.

    The lookup: this sensor's device, its device_tracker, the tracker's
    ``ap_mac`` (only present while it is connected), the access point device
    of this integration with that MAC, and that device's area name. Each step
    that finds nothing leaves the state unknown. The ``debug_`` attributes are
    temporary.
    """

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_translation_key = "room"

    def __init__(self, hub: Hub, mac: str) -> None:
        """Initialize the sensor."""
        self.hub = hub
        self.mac = mac
        self._attr_unique_id = f"{mac}-{KIND_ROOM}"
        self._attr_device_info = client_device_info(hub, mac)
        self._result = RoomResult()
        self._person: str | None = None
        self._config: PersonConfig | None = None
        self._sighting: str | None = None
        self._room_since: float | None = None

    @property
    def available(self) -> bool:
        """Never unavailable."""
        return True

    @property
    def native_value(self) -> str | None:
        """Return the room, or None (shown as unknown) when it is not known."""
        return self._result.room

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return how the room was chosen, and temporary debugging details."""
        attributes: dict[str, Any] = {
            "basis": self._result.basis,
            "confidence": self._result.confidence,
            "debug_ap_mac": self._result.ap_mac,
            "debug_ap_device": self._result.ap_name,
            "debug_person": self._person,
            "debug_candidates": list(self._result.candidates),
        }
        if self._person:
            attributes["debug_sighting"] = self._sighting
            attributes["debug_config_found"] = self._config is not None
            if self._config is not None:
                attributes.update(
                    {f"debug_{key}": value for key, value in
                     self._config.as_attributes().items()}
                )
        return attributes

    # ------------------------------------------------------------ the lookup

    def _canonical_area(self, name: str) -> str | None:
        """Return the name of the area called ``name``, or None."""
        area = ar.async_get(self.hass).async_get_area_by_name(name)
        return area.name if area else None

    def _rooms(self) -> RoomsConfig:
        """Return the configured rooms."""
        return self.hass.data.get(DATA_ROOMS) or RoomsConfig({})

    def _room_sensor_on(self, room: str) -> bool:
        """Return True if the room's occupancy sensor is on."""
        config = self._rooms().get(room)
        if config is None or not config.occupancy_sensor:
            return False
        state = self.hass.states.get(config.occupancy_sensor)
        return state is not None and state.state == "on"

    def _room_must_be_on(self, room: str) -> bool:
        """Return True if the room is configured with must_be_on."""
        config = self._rooms().get(room)
        return config is not None and config.must_be_on

    def _sensor_age(self, room: str) -> float | None:
        """Return seconds since the room's occupancy sensor last changed."""
        config = self._rooms().get(room)
        state = (
            self.hass.states.get(config.occupancy_sensor)
            if config is not None and config.occupancy_sensor
            else None
        )
        return time.time() - state.last_changed.timestamp() if state else None

    def _entity_state(self, entity_id: str) -> str | None:
        state = self.hass.states.get(entity_id)
        return state.state if state else None

    def _inside(self, room: str) -> list[Occupant]:
        """Return who is in a room (from its People sensor) and where they are on the network."""
        area = ar.async_get(self.hass).async_get_area_by_name(room)
        if area is None:
            return []
        entity_id = er.async_get(self.hass).async_get_entity_id(
            "sensor", DOMAIN, _room_unique_id(area.id)
        )
        state = self.hass.states.get(entity_id) if entity_id else None
        people = (state.attributes.get("people") if state else None) or []
        best = winners(_person_observations(self.hass))
        inside: list[Occupant] = []
        for person in people:
            ap_area, signal = None, None
            observed = best.get(person)
            tracker = (
                self.hass.states.get(observed.tracker)
                if observed and observed.tracker
                else None
            )
            if tracker is not None:
                found = self._find_ap(tracker.attributes.get("ap_mac") or "")
                ap_area = found[1] if found else None
                try:
                    signal = float(tracker.attributes.get("signal"))
                except (TypeError, ValueError):
                    signal = None
            inside.append(Occupant(person, ap_area, signal))
        return inside

    @callback
    def _refresh(self) -> bool:
        """Look everything up again; return True if anything changed."""
        tracker_id = self._tracker_entity_id()
        state = self.hass.states.get(tracker_id) if tracker_id else None
        person = self.hub.person_for(tracker_id)
        people = self.hass.data.get(DATA_PEOPLE, {})
        config = people.get(person) if person else None
        sighting = None
        if person:
            found = self.hass.data[DATA_SIGHTINGS].active(person, time.time())
            sighting = found.room if found else None
        rules = self.hass.data.get(DATA_RADIO) or {}
        radio_rule = None
        if rules:

            def radio_rule(radio: str | None, ap_area: str | None) -> str | None:
                return radio_room(
                    rules,
                    radio,
                    ap_area,
                    canonical=self._canonical_area,
                    sensor_on=self._room_sensor_on,
                    room_must_be_on=self._room_must_be_on,
                )

        now = time.time()
        settings = self.hass.data.get(DATA_SETTINGS) or Settings()
        context = Context(
            rooms=self._rooms(),
            settings=settings,
            access_points=self.hass.data.get(DATA_ACCESS_POINTS) or {},
            canonical=self._canonical_area,
            sensor_on=self._room_sensor_on,
            sensor_age=self._sensor_age,
            entity_state=self._entity_state,
            inside=self._inside,
            person=person,
            person_config=config,
            bedrooms=[c.bedroom for c in people.values() if c.bedroom],
            night=settings.is_night(dt_util.now().time()),
            current_room=self._result.room,
            current_age=(now - self._room_since) if self._room_since else None,
            tracker_age=(
                now - state.last_updated.timestamp() if state is not None else None
            ),
        )

        def placer(ap_area: str | None, signal: float | None) -> RoomResult | None:
            return place(context, ap_area, signal)

        result = find_room(
            state.state if state else None,
            state.attributes if state else {},
            self._find_ap,
            sighting_room=sighting,
            radio_rule=radio_rule,
            placer=placer,
        )
        changed = (result, person, config, sighting) != (
            self._result,
            self._person,
            self._config,
            self._sighting,
        )
        if result.room != self._result.room:
            self._room_since = now
        self._result, self._person, self._config = result, person, config
        self._sighting = sighting
        return changed

    @callback
    def _on_change(self, *_: Any) -> None:
        """Something the lookup depends on changed."""
        if self._refresh():
            self.async_write_ha_state()

    @callback
    def _is_input(self, event_data: Any) -> bool:
        """Return True for a state change the room finder reads."""
        entity_id: str = event_data["entity_id"]
        if entity_id in self._rooms().entities:
            return True
        if not entity_id.startswith("sensor."):
            return False
        reg = er.async_get(self.hass).async_get(entity_id)
        return (
            reg is not None
            and reg.platform == DOMAIN
            and reg.unique_id.endswith(f"-{KIND_PEOPLE}")
        )

    async def async_added_to_hass(self) -> None:
        """Follow the tracker, the person links, the configuration and the areas."""
        for signal in (
            self.hub.signal_client(self.mac),
            self.hub.signal_guests,
            self.hub.signal_config,
            SIGNAL_SIGHTING,
        ):
            self.async_on_remove(
                async_dispatcher_connect(self.hass, signal, self._on_change)
            )
        for event in (dr.EVENT_DEVICE_REGISTRY_UPDATED, ar.EVENT_AREA_REGISTRY_UPDATED):
            self.async_on_remove(self.hass.bus.async_listen(event, self._on_change))
        # Occupancy sensors, hints, the special purpose switches, and who is in
        # a room can all change the answer.
        self.async_on_remove(
            self.hass.bus.async_listen(
                EVENT_STATE_CHANGED, self._on_change, event_filter=self._is_input
            )
        )
        # Some answers depend on time alone: a gate closing, a loiter running
        # out, a trap release, the start of night.
        self.async_on_remove(
            async_track_time_interval(
                self.hass, self._on_change, timedelta(seconds=10)
            )
        )
        self._refresh()


class ClientDistance(_ClientLookup, SensorEntity):
    """Estimated distance from the access point the client is on.

    From the signal strength with the log-distance model, using the access
    point's reference signal and path loss exponent and the device's signal
    correction, which are the number entities. Unknown while the client is not
    connected or has no signal.
    """

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_translation_key = "ap_distance"
    _attr_device_class = SensorDeviceClass.DISTANCE
    _attr_native_unit_of_measurement = UnitOfLength.METERS
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, hub: Hub, mac: str) -> None:
        """Initialize the sensor."""
        self.hub = hub
        self.mac = mac
        self._attr_unique_id = f"{mac}-{KIND_DISTANCE}"
        self._attr_device_info = client_device_info(hub, mac)
        self._result: Distance | None = None
        self._ap_name: str | None = None
        self._watched: frozenset[str] = frozenset()

    @property
    def available(self) -> bool:
        """Never unavailable."""
        return True

    @property
    def native_value(self) -> float | None:
        """Return the distance in metres, or None (shown as unknown)."""
        return self._result.metres if self._result else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return how reliable the estimate is and what it was based on."""
        result = self._result
        return {
            "confidence": result.confidence if result else None,
            "band": result.band if result else None,
            "access_point": self._ap_name if result else None,
            "reference_signal": result.reference if result else None,
            "path_loss_exponent": result.exponent if result else None,
        }

    def _number(self, unique_id: str, default: float) -> tuple[float, str | None]:
        """Return the value of one of this integration's numbers, and its entity ID."""
        entity_id = er.async_get(self.hass).async_get_entity_id(
            "number", DOMAIN, unique_id
        )
        state = self.hass.states.get(entity_id) if entity_id else None
        try:
            return float(state.state), entity_id  # type: ignore[union-attr]
        except (AttributeError, TypeError, ValueError):
            return default, entity_id

    @callback
    def _refresh(self) -> bool:
        """Work the distance out again; return True if anything changed."""
        tracker_id = self._tracker_entity_id()
        state = self.hass.states.get(tracker_id) if tracker_id else None
        result: Distance | None = None
        ap_name: str | None = None
        watched: set[str] = set()
        ap_mac = state.attributes.get("ap_mac") if state else None
        if state is not None and state.state == "home" and ap_mac:
            reference, ref_id = self._number(
                f"{ap_mac}-reference-signal", DEFAULT_REFERENCE_SIGNAL
            )
            exponent, exp_id = self._number(
                f"{ap_mac}-path-loss-exponent", DEFAULT_PATH_LOSS_EXPONENT
            )
            correction, cor_id = self._number(
                f"{self.mac}-{KIND_SIGNAL_CORRECTION}", 0.0
            )
            watched = {i for i in (ref_id, exp_id, cor_id) if i}
            result = estimate(
                state.attributes.get("signal"),
                state.attributes.get("radio"),
                reference,
                exponent,
                correction,
            )
            found = self._find_ap(ap_mac)
            ap_name = found[0] if found else None
        self._watched = frozenset(watched)
        changed = (result, ap_name) != (self._result, self._ap_name)
        self._result, self._ap_name = result, ap_name
        return changed

    @callback
    def _on_change(self, *_: Any) -> None:
        if self._refresh():
            self.async_write_ha_state()

    @callback
    def _is_watched(self, event_data: Any) -> bool:
        return event_data["entity_id"] in self._watched

    async def async_added_to_hass(self) -> None:
        """Follow the tracker and the numbers the estimate uses."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, self.hub.signal_client(self.mac), self._on_change
            )
        )
        self.async_on_remove(
            self.hass.bus.async_listen(
                dr.EVENT_DEVICE_REGISTRY_UPDATED, self._on_change
            )
        )
        self.async_on_remove(
            self.hass.bus.async_listen(
                EVENT_STATE_CHANGED, self._on_change, event_filter=self._is_watched
            )
        )
        self._refresh()


class RoomPeople(SensorEntity):
    """The people in a room: how many, and who as an attribute.

    A person is in the room their most confident tracker's Room sensor says,
    for every person that has one of this integration's trackers. The room is
    matched by the name of its area, without regard to case.
    """

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_translation_key = "people"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, hub: Hub, area: ar.AreaEntry) -> None:
        """Initialize the sensor."""
        self.hub = hub
        self.area_id = area.id
        self._area_name = area.name
        self._attr_unique_id = _room_unique_id(area.id)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"room-{area.id}")},
            name=area.name,
            manufacturer=MANUFACTURER,
            model="Room",
            entry_type=dr.DeviceEntryType.SERVICE,
            suggested_area=area.name,
        )
        self._people: tuple[str, ...] = ()

    @property
    def available(self) -> bool:
        """Never unavailable."""
        return True

    @property
    def native_value(self) -> int:
        """Return how many people are in the room."""
        return len(self._people)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the person entities in the room and its occupancy sensor."""
        rooms: RoomsConfig = self.hass.data.get(DATA_ROOMS) or RoomsConfig({})
        room = rooms.get(self._area_name)
        return {
            "people": list(self._people),
            "occupancy_sensor": room.occupancy_sensor if room else None,
        }

    def _observations(self) -> list[Observation]:
        return _person_observations(self.hass)

    @callback
    def _refresh(self) -> bool:
        area = ar.async_get(self.hass).async_get_area(self.area_id)
        if area is not None:
            self._area_name = area.name
        people = occupants(self._area_name, self._observations())
        changed = people != self._people
        self._people = people
        return changed

    @callback
    def _on_change(self, *_: Any) -> None:
        if self._refresh():
            self.async_write_ha_state()

    @callback
    def _is_input(self, event_data: Any) -> bool:
        entity_id: str = event_data["entity_id"]
        if entity_id.startswith("person."):
            return True
        if not entity_id.startswith("sensor."):
            return False
        reg = er.async_get(self.hass).async_get(entity_id)
        return (
            reg is not None
            and reg.platform == DOMAIN
            and reg.unique_id.endswith(f"-{KIND_ROOM}")
        )

    async def async_added_to_hass(self) -> None:
        """Follow the people and their Room sensors."""
        self.async_on_remove(
            self.hass.bus.async_listen(
                EVENT_STATE_CHANGED, self._on_change, event_filter=self._is_input
            )
        )
        self.async_on_remove(
            self.hass.bus.async_listen(ar.EVENT_AREA_REGISTRY_UPDATED, self._on_change)
        )
        self._refresh()
