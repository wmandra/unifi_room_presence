"""Sensors: the guest summary, and the room and distance of a client."""

from __future__ import annotations

import logging
import time
from dataclasses import replace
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

from . import staleness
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
    KIND_LAST_OCCUPIED,
    KIND_PEOPLE,
    KIND_ROOM,
    KIND_SIGNAL_CORRECTION,
    KIND_STATUS,
    MANUFACTURER,
    SIGNAL_SIGHTING,
)
from .distance import Distance, estimate
from .hub import Hub
from .finder import Context, Occupant, place
from .occupants import Observation, occupants, winners
from .people import PersonConfig
from .radio import radio_room
from .room_people import (
    RoomEntity,
    async_setup_room_entities,
    person_observations,
    room_unique_id,
)
from .rooms import RoomsConfig
from .settings import Settings
from .sightings import BASIS_MANUAL, manual_sighting_line
from .room import BASIS_STALE, RoomResult, find_room
from .hub_extras import ApClients, UnknownLocation, async_setup_ap_entities
from .room_extras import LastOccupied, RoomStatus

_LOGGER = logging.getLogger(__name__)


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
    async_setup_room_entities(
        hass, entry, hub, async_add_entities, "sensor", KIND_PEOPLE, RoomPeople
    )
    async_setup_room_entities(
        hass, entry, hub, async_add_entities, "sensor", KIND_LAST_OCCUPIED, LastOccupied
    )
    async_setup_room_entities(
        hass, entry, hub, async_add_entities, "sensor", KIND_STATUS, RoomStatus
    )
    async_add_entities([UnknownLocation(hub)])
    async_setup_ap_entities(hass, entry, hub, async_add_entities, ApClients)


class RoomPeople(RoomEntity, SensorEntity):
    """The people in a room: how many, and who as an attribute."""

    kind = KIND_PEOPLE
    _attr_translation_key = "people"
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> int:
        """Return how many people are in the room."""
        return len(self._people)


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
    that finds nothing leaves the state unknown.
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
        self._sighting: Any = None
        self._hints: tuple[str, ...] = ()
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
        """Return how the room was chosen and how sure that is."""
        return {
            "basis": self._result.basis,
            "confidence": self._result.confidence,
        }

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

    def _changed(self, mac: str | None) -> float | None:
        """Return when the client's signal or AP last differed (staleness.py), if known."""
        tracker = self.hub.trackers.get(mac) if mac else None
        seen = getattr(tracker, "seen", None)
        return seen.changed if seen is not None else None

    def _inside(self, room: str) -> list[Occupant]:
        """Return who is in a room (from its People sensor) and where they are on the network."""
        area = ar.async_get(self.hass).async_get_area_by_name(room)
        if area is None:
            return []
        entity_id = er.async_get(self.hass).async_get_entity_id(
            "sensor", DOMAIN, room_unique_id(area.id, KIND_PEOPLE)
        )
        state = self.hass.states.get(entity_id) if entity_id else None
        people = (state.attributes.get("people") if state else None) or []
        best = winners(person_observations(self.hass))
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
            attrs = tracker.attributes if tracker is not None else {}
            inside.append(
                Occupant(
                    person,
                    ap_area,
                    signal,
                    six_ghz_capable=bool(attrs.get("six_ghz_capable")),
                    on_6ghz=attrs.get("radio") == "6e",
                    changed=self._changed(attrs.get("mac")),
                )
            )
        return inside

    @callback
    def _refresh(self) -> bool:
        """Look everything up again; return True if anything changed."""
        tracker_id = self._tracker_entity_id()
        state = self.hass.states.get(tracker_id) if tracker_id else None
        person = self.hub.person_for(tracker_id)
        people = self.hass.data.get(DATA_PEOPLE, {})
        config = people.get(person) if person else None
        now = time.time()
        sighting, hints = None, ()
        if person:
            store = self.hass.data[DATA_SIGHTINGS]
            sighting = store.best(person, now)
            hints = tuple(store.hint_rooms(person, now))
        rules = self.hass.data.get(DATA_RADIO) or {}
        radio_rule = None
        if rules:

            def radio_rule(
                radio: str | None, ap_area: str | None, signal: float | None
            ) -> str | None:
                return radio_room(
                    rules,
                    radio,
                    ap_area,
                    signal=signal,
                    canonical=self._canonical_area,
                    sensor_on=self._room_sensor_on,
                    room_must_be_on=self._room_must_be_on,
                )

        settings = self.hass.data.get(DATA_SETTINGS) or Settings()
        night = settings.is_night(dt_util.now().time())
        tracker = self.hub.trackers.get(self.mac)
        seen = getattr(tracker, "seen", None)
        stale = staleness.status(seen, now, settings, night) if seen else staleness.OK
        frozen = bool(seen) and staleness.signal_frozen(seen, now, settings, night)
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
            night=night,
            current_room=self._result.room,
            current_age=(now - self._room_since) if self._room_since else None,
            staleness=stale,
            hint_rooms=hints,
            six_ghz_capable=bool(state and state.attributes.get("six_ghz_capable")),
            on_6ghz=bool(state and state.attributes.get("radio") == "6e"),
            changed=self._changed(self.mac),
        )

        radio = (state.attributes if state else {}).get("radio")

        def placer(ap_area: str | None, signal: float | None) -> RoomResult | None:
            if frozen:
                # Reports keep coming but the signal has not differed for
                # max_stale_signal seconds: it cannot be trusted. No room, as for
                # a client that has just connected (the next evaluation has no
                # current room, so no gate holds anyone). A sighting, a client
                # that is not home and a radio rule are answered before this.
                return RoomResult(basis=BASIS_STALE)
            return place(context, ap_area, signal, radio)

        result = find_room(
            state.state if state else None,
            state.attributes if state else {},
            self._find_ap,
            sighting=sighting,
            radio_rule=radio_rule,
            placer=placer,
        )
        if (
            settings.log_manual_sightings
            and person
            and sighting is not None
            and sighting.basis == BASIS_MANUAL
            and (self._sighting is None or sighting.set_at != self._sighting.set_at)
        ):
            # A new manual sighting: the person really is there. Log what the
            # finder says without it, to tune the signal bands.
            # The sighting is also kept as a hint, so leave its room out.
            alone = replace(
                context,
                hint_rooms=tuple(
                    h for h in hints if str(h).lower() != sighting.room.lower()
                ),
            )
            own = find_room(
                state.state if state else None,
                state.attributes if state else {},
                self._find_ap,
                radio_rule=radio_rule,
                placer=lambda ap_area, signal: (
                    RoomResult(basis=BASIS_STALE) if frozen else place(alone, ap_area, signal, radio)
                ),
            )
            _LOGGER.info(
                manual_sighting_line(
                    person,
                    self.mac,
                    sighting.room,
                    own,
                    state.attributes if state else {},
                    stale,
                )
            )
        changed = (result, person, config, sighting, hints) != (
            self._result,
            self._person,
            self._config,
            self._sighting,
            self._hints,
        )
        if result.room != self._result.room:
            self._room_since = now
        self._result, self._person, self._config = result, person, config
        self._sighting, self._hints = sighting, hints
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


