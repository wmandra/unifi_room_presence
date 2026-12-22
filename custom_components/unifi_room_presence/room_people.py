"""What the room sensors share: who is in a room, and the room devices they live on."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DATA_ROOMS, DOMAIN, KIND_ROOM, MANUFACTURER
from .hub import Hub
from .occupants import Observation, occupants
from .rooms import RoomConfig, RoomsConfig


def room_unique_id(area_id: str, kind: str) -> str:
    """Return the unique id of a room entity of a kind (people, occupied)."""
    return f"room-{area_id}-{kind}"


def _tracker_room_state(hass: HomeAssistant, tracker_id: str) -> Any:
    """Return the state of the Room sensor of one of this integration's trackers."""
    registry = er.async_get(hass)
    tracker = registry.async_get(tracker_id)
    if tracker is None or tracker.platform != DOMAIN or not tracker.device_id:
        return None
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
        return state
    return None


def person_observations(hass: HomeAssistant) -> list[Observation]:
    """Return the Room sensor reading of every tracker of this integration, per person."""
    found: list[Observation] = []
    for person in hass.states.async_all("person"):
        for tracker_id in person.attributes.get("device_trackers") or []:
            state = _tracker_room_state(hass, tracker_id)
            if state is None:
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


def guest_rooms(hass: HomeAssistant, hub: Hub) -> list[tuple[str, str]]:
    """Return (entity_id, room) for every connected guest device that has a room."""
    found: list[tuple[str, str]] = []
    for tracker in hub.trackers.values():
        if not (tracker.is_connected and tracker.is_guest):
            continue
        state = _tracker_room_state(hass, tracker.entity_id)
        if state is not None:
            found.append((tracker.entity_id, state.state))
    return found


def people_not_placed(hass: HomeAssistant) -> list[str]:
    """Return the person entities that are home but have no room, sorted."""
    placed = {observation.person for observation in person_observations(hass)}
    return sorted(
        state.entity_id
        for state in hass.states.async_all("person")
        if state.state == "home" and state.entity_id not in placed
    )


def guests_in(room: str, placed: list[tuple[str, str]]) -> tuple[str, ...]:
    """Return the entity ids of the guest devices in a room, ignoring case."""
    wanted = room.strip().casefold()
    return tuple(sorted(n for n, r in placed if r.strip().casefold() == wanted))


class RoomEntity:
    """What a room's People and Occupied entities have in common.

    A person is in the room their most confident tracker's Room sensor says,
    for every person that has one of this integration's trackers. The room is
    matched by the name of its area, without regard to case. The entities sit
    on one device per room, which is an Area, and are never unavailable.
    """

    _attr_should_poll = False
    _attr_has_entity_name = True
    kind: str

    def __init__(self, hub: Hub, area: ar.AreaEntry) -> None:
        """Initialize the entity."""
        self.hub = hub
        self.area_id = area.id
        self._area_name = area.name
        self._attr_unique_id = room_unique_id(area.id, self.kind)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"room-{area.id}")},
            name=area.name,
            manufacturer=MANUFACTURER,
            model="Room",
            entry_type=dr.DeviceEntryType.SERVICE,
            suggested_area=area.name,
        )
        self._people: tuple[str, ...] = ()
        self._guests: tuple[str, ...] = ()

    @property
    def available(self) -> bool:
        """Never unavailable."""
        return True

    def _occupancy_sensor(self) -> str | None:
        rooms: RoomsConfig = self.hass.data.get(DATA_ROOMS) or RoomsConfig({})
        room = rooms.get(self._area_name)
        return room.occupancy_sensor if room else None

    def _sensor_on(self) -> bool:
        sensor = self._occupancy_sensor()
        return bool(sensor) and self.hass.states.is_state(sensor, "on")

    def occupied(self) -> bool:
        """Return True when a person or a guest device is here, or the occupancy sensor is on."""
        return bool(self._people) or bool(self._guests) or self._sensor_on()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the person entities and their names, the guest device entities and the occupancy sensor."""
        return {
            "people": list(self._people),
            "names": [self._name(person) for person in self._people],
            "guests": list(self._guests),
            "occupancy_sensor": self._occupancy_sensor(),
        }

    def _name(self, person: str) -> str:
        """The friendly name of a person entity, or its id without the domain."""
        state = self.hass.states.get(person)
        name = state.attributes.get("friendly_name") if state else None
        return str(name) if name else person.split(".", 1)[-1]

    def _observations(self) -> list[Observation]:
        return person_observations(self.hass)

    @callback
    def _refresh(self) -> None:
        area = ar.async_get(self.hass).async_get_area(self.area_id)
        if area is not None:
            self._area_name = area.name
        self._people = occupants(self._area_name, self._observations())
        self._guests = guests_in(self._area_name, guest_rooms(self.hass, self.hub))

    @callback
    def _on_change(self, *_: Any) -> None:
        self._refresh()
        self.async_write_ha_state()  # type: ignore[attr-defined]

    @callback
    def _is_input(self, event_data: Any) -> bool:
        entity_id: str = event_data["entity_id"]
        if entity_id.startswith("person."):
            return True
        # Not this room's own Occupied sensor: that would loop (see RoomOccupied).
        if entity_id == self._occupancy_sensor() and entity_id != getattr(self, "entity_id", None):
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
        """Follow the people, their Room sensors, the occupancy sensor and the areas."""
        self.async_on_remove(  # type: ignore[attr-defined]
            self.hass.bus.async_listen(  # type: ignore[attr-defined]
                EVENT_STATE_CHANGED, self._on_change, event_filter=self._is_input
            )
        )
        self.async_on_remove(  # type: ignore[attr-defined]
            self.hass.bus.async_listen(ar.EVENT_AREA_REGISTRY_UPDATED, self._on_change)  # type: ignore[attr-defined]
        )
        self.async_on_remove(  # type: ignore[attr-defined]
            async_dispatcher_connect(self.hass, self.hub.signal_config, self._on_change)  # type: ignore[attr-defined]
        )
        for signal in (self.hub.signal_summary, self.hub.signal_guests):
            self.async_on_remove(  # type: ignore[attr-defined]
                async_dispatcher_connect(self.hass, signal, self._on_change)  # type: ignore[attr-defined]
            )
        self._refresh()


@callback
def async_setup_room_entities(
    hass: HomeAssistant,
    entry: ConfigEntry,
    hub: Hub,
    async_add_entities: AddConfigEntryEntitiesCallback,
    domain: str,
    kind: str,
    factory: Callable[[Hub, ar.AreaEntry], RoomEntity],
    include: Callable[[RoomConfig], bool] | None = None,
) -> None:
    """Give each configured room that is an Area a device with an entity of a kind.

    Follows the configuration (after a reload) and the areas: a room appears
    when its area exists, and goes when it is no longer configured. With
    ``include``, only the rooms it accepts get the entity (the entity of a room
    that stops being accepted is removed).
    """
    added: set[str] = set()
    suffix = f"-{kind}"

    @callback
    def _sync(*_: Any) -> None:
        areas = ar.async_get(hass)
        rooms: RoomsConfig = hass.data.get(DATA_ROOMS) or RoomsConfig({})
        wanted = {}
        for room in rooms:
            if include is not None and not include(room):
                continue
            area = areas.async_get_area_by_name(room.name)
            if area is not None:
                wanted[area.id] = area

        registry = er.async_get(hass)
        devices = dr.async_get(hass)
        for reg in er.async_entries_for_config_entry(registry, entry.entry_id):
            if reg.domain != domain or not reg.unique_id.startswith("room-"):
                continue
            if not reg.unique_id.endswith(suffix):
                continue
            area_id = reg.unique_id[len("room-") : -len(suffix)]
            if area_id in wanted:
                continue
            added.discard(area_id)
            registry.async_remove(reg.entity_id)
            if reg.device_id and not er.async_entries_for_device(
                registry, reg.device_id
            ):
                devices.async_remove_device(reg.device_id)

        new = [
            factory(hub, area) for area_id, area in wanted.items()
            if area_id not in added
        ]
        added.update(entity.area_id for entity in new)
        if new:
            async_add_entities(new)

    _sync()
    entry.async_on_unload(async_dispatcher_connect(hass, hub.signal_config, _sync))
    entry.async_on_unload(hass.bus.async_listen(ar.EVENT_AREA_REGISTRY_UPDATED, _sync))
