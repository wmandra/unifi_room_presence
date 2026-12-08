"""Import smoke test and a few class checks, against stand-ins for HA.

This catches typos, bad names and syntax in the Home Assistant facing
modules. It cannot prove they work with the real Home Assistant or a real
controller.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import importlib
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import stubs  # noqa: E402

stubs.install()

PKG = "custom_components.unifi_room_presence"
MODULES = [
    "const",
    "guest",
    "hub",
    "config_flow",
    "device_tracker",
    "binary_sensor",
    "sensor",
    "image",
    "people",
    "access_points",
    "settings",
    "rooms",
    "room",
    "radio",
    "sightings",
    "distance",
    "occupants",
    "client_entities",
    "number",
    "event",
    "hub_extras",
    "room_extras",
    "room_people",
    "__init__",
]


def _load(name):
    target = PKG if name == "__init__" else f"{PKG}.{name}"
    return importlib.import_module(target)


def test_all_modules_import():
    for name in MODULES:
        _load(name)


def _fake_client(raw):
    return SimpleNamespace(raw=raw)


class _FakeStates:
    def __init__(self, states):
        self._states = states

    def async_all(self, domain=None):
        return self._states


def _make_hub(options=None, clients=None, clients_all=None, persons=None):
    hub_mod = _load("hub")
    hub = hub_mod.Hub.__new__(hub_mod.Hub)
    hub.hass = SimpleNamespace(
        states=_FakeStates(
            [
                SimpleNamespace(attributes={"device_trackers": value})
                for value in (persons or [])
            ]
        )
    )
    hub.entry = SimpleNamespace(options=options or {}, entry_id="e1")
    hub.api = SimpleNamespace(
        clients=SimpleNamespace(get=lambda mac: (clients or {}).get(mac)),
        clients_all=SimpleNamespace(get=lambda mac: (clients_all or {}).get(mac)),
    )
    hub.site = "default"
    hub.controller_id = "ctrl"
    hub.available = True
    hub.linked = set()
    hub.trackers = {}
    hub.seen_macs = set()
    return hub


def test_options_defaults():
    hub = _make_hub()
    assert hub.ssid_filter == []
    assert hub.detection_time == 120
    assert hub.enable_new_trackers is False
    assert hub.track_guests is True
    assert hub.follow_guest_status is False
    assert hub.guest_expiry_days == 14


def test_options_values():
    hub = _make_hub(
        options={
            "ssid_filter": ["Home"],
            "detection_time": 90.0,
            "enable_new_trackers": True,
            "track_guests": False,
            "follow_guest_status": True,
            "guest_expiry_days": 7.0,
        }
    )
    assert hub.ssid_filter == ["Home"]
    assert hub.detection_time == 90
    assert hub.enable_new_trackers is True
    assert hub.track_guests is False
    assert hub.follow_guest_status is True
    assert hub.guest_expiry_days == 7


def test_client_raw_prefers_active_then_known():
    active = _fake_client({"mac": "a", "essid": "Home"})
    known = _fake_client({"mac": "b", "last_seen": 5})
    hub = _make_hub(clients={"a": active}, clients_all={"b": known})
    assert hub.client_raw("a")["essid"] == "Home"
    assert hub.client_raw("b")["last_seen"] == 5
    assert hub.client_raw("c") == {}


def test_client_raw_falls_back_to_known_for_missing_values():
    mac = "a"
    active = _fake_client({"mac": mac, "essid": "Home", "name": "", "ip": "1.2.3.4"})
    known = _fake_client(
        {"mac": mac, "name": "Alice - iPhone", "hostname": "iPhone", "essid": "Old"}
    )
    hub = _make_hub(clients={mac: active}, clients_all={mac: known})
    raw = hub.client_raw(mac)
    assert raw["name"] == "Alice - iPhone"  # empty active value falls back
    assert raw["hostname"] == "iPhone"  # missing in active
    assert raw["essid"] == "Home"  # active wins when it has a value
    assert raw["ip"] == "1.2.3.4"
    # Falsy but meaningful values from the active list are kept.
    active = _fake_client({"mac": mac, "is_guest": False})
    known = _fake_client({"mac": mac, "is_guest": True})
    hub = _make_hub(clients={mac: active}, clients_all={mac: known})
    assert hub.client_raw(mac)["is_guest"] is False


def test_same_hostname_different_macs_get_separate_trackers():
    tracker_mod = _load("device_tracker")
    macs = ["aa:aa:aa:aa:aa:01", "aa:aa:aa:aa:aa:02"]
    clients = {m: _fake_client({"mac": m, "hostname": "iPhone"}) for m in macs}
    hub = _make_hub(clients=clients)
    trackers = [tracker_mod.ClientTracker(hub, m) for m in macs]
    assert {t.mac_address for t in trackers} == set(macs)
    assert {t._attr_name for t in trackers} == {"iPhone"}


def test_hub_guest_rules():
    mac = "aa:bb:cc:dd:ee:ff"
    flagged = _fake_client({"is_guest": True})
    plain = _fake_client({"is_guest": False})
    hub = _make_hub(clients={mac: plain})
    hub.linked = {"device_tracker.alice_phone"}
    assert hub.is_guest("device_tracker.alice_phone", mac) is False
    assert hub.is_guest("device_tracker.other", mac) is True
    assert hub.is_guest(None, mac) is True

    hub = _make_hub(
        options={"follow_guest_status": True}, clients={mac: flagged}
    )
    hub.linked = {"device_tracker.alice_phone"}
    assert hub.is_guest("device_tracker.alice_phone", mac) is True


def test_refresh_linked_reads_person_attributes():
    hub = _make_hub(
        persons=[
            ["device_tracker.alice_phone", "device_tracker.alice_watch"],
            ["device_tracker.bob_phone"],
            None,
        ]
    )
    hub._refresh_linked()
    assert hub.linked == {
        "device_tracker.alice_phone",
        "device_tracker.alice_watch",
        "device_tracker.bob_phone",
    }


def test_tracker_attributes_and_home_state():
    tracker_mod = _load("device_tracker")
    mac = "aa:bb:cc:dd:ee:ff"
    raw = {
        "mac": mac,
        "name": "Alice - iPhone",
        "oui": "Apple",
        "ap_mac": "11:22:33:44:55:66",
        "essid": "Home",
        "signal": -50,
        "rssi": 44,
        "radio": "na",
        "is_guest": False,
        "_is_guest_by_uap": False,
        "last_seen": 0,
        "ip": "10.0.0.5",
        "hostname": "iPhone",
    }
    client = _fake_client(raw)
    hub = _make_hub(clients={mac: client})
    hub.hass = SimpleNamespace(states=_FakeStates([]))

    tracker = tracker_mod.ClientTracker(hub, mac)
    tracker.entity_id = "device_tracker.alice_phone"
    tracker.hass = hub.hass

    # Never seen recently: away, static attributes only.
    tracker._recompute()
    assert tracker.is_connected is False
    attrs = tracker.extra_state_attributes
    assert attrs["mac"] == mac
    assert "signal" not in attrs
    assert attrs["guest"] is True

    # Seen just now: home, full attributes.
    import time

    raw["last_seen"] = time.time()
    tracker._recompute()
    assert tracker.is_connected is True
    attrs = tracker.extra_state_attributes
    assert attrs["signal"] == -50
    assert attrs["ap_mac"] == "11:22:33:44:55:66"
    assert attrs["_is_guest_by_uap"] is False
    assert tracker.ip_address == "10.0.0.5"

    # Linked to a person: not a guest.
    hub.linked = {"device_tracker.alice_phone"}
    assert tracker.extra_state_attributes["guest"] is False

    # Outside the SSID filter: away.
    hub.entry.options["ssid_filter"] = ["Other"]
    tracker._recompute()
    assert tracker.is_connected is False


def test_tracker_registry_default_follows_option():
    tracker_mod = _load("device_tracker")
    mac = "aa:bb:cc:dd:ee:ff"
    hub = _make_hub(options={"enable_new_trackers": True})
    tracker = tracker_mod.ClientTracker(hub, mac)
    assert tracker.entity_registry_enabled_default is True

    hub = _make_hub()
    tracker = tracker_mod.ClientTracker(hub, mac)
    assert tracker.entity_registry_enabled_default is False


def test_tracker_name_is_the_alias_when_known():
    tracker_mod = _load("device_tracker")
    mac = "aa:bb:cc:dd:ee:ff"
    active = _fake_client({"mac": mac, "hostname": "iPhone"})
    known = _fake_client({"mac": mac, "name": "Alice - iPhone"})
    hub = _make_hub(clients={mac: active}, clients_all={mac: known})
    assert tracker_mod.ClientTracker(hub, mac)._attr_name == "Alice - iPhone"
    # Nothing known about the client: no name, so the entity ID uses the MAC.
    assert tracker_mod.ClientTracker(_make_hub(), mac)._attr_name is None


def test_signal_and_rssi_are_unrecorded():
    const = _load("const")
    tracker_mod = _load("device_tracker")
    assert {"signal", "rssi"} <= set(const.UNRECORDED_ATTRIBUTES)
    assert {"signal", "rssi"} <= set(tracker_mod.ClientTracker._unrecorded_attributes)
    # Both are still exposed as attributes while connected.
    assert {"signal", "rssi"} <= set(const.CLIENT_CONNECTED_ATTRIBUTES)


def test_client_room_and_distance_start_unknown():
    sensor_mod = _load("sensor")
    mac = "aa:bb:cc:dd:ee:ff"
    hub = _make_hub(clients={mac: _fake_client({"mac": mac, "name": "Alice - iPhone"})})
    room = sensor_mod.ClientRoom(hub, mac)
    assert room._attr_unique_id == f"{mac}-room"
    assert room.native_value is None
    assert room.available is True
    attrs = room.extra_state_attributes
    assert attrs["basis"] is None and attrs["confidence"] == 0
    assert set(attrs) == {"basis", "confidence"}
    assert room._attr_device_info["name"] == "Alice - iPhone"
    assert room._attr_device_info["via_device"] == ("unifi_room_presence", "ctrl")
    (connection,) = room._attr_device_info["connections"]
    assert connection[1] == mac

    distance = sensor_mod.ClientDistance(hub, mac)
    assert distance._attr_unique_id == f"{mac}-distance"
    assert distance.native_value is None
    assert distance.available is True
    assert distance.extra_state_attributes == {
        "confidence": None, "band": None, "access_point": None,
        "reference_signal": None, "path_loss_exponent": None,
    }


def test_room_people_sensor_starts_empty_on_a_device_of_its_own():
    sensor_mod = _load("sensor")
    area = SimpleNamespace(id="area1", name="Kitchen")
    people = sensor_mod.RoomPeople(_make_hub(), area)
    assert people._attr_unique_id == "room-area1-people"
    assert people.native_value == 0 and people.available is True
    rooms_mod = _load("rooms")
    block = {"rooms": {"kitchen": {"occupancy_sensor": "binary_sensor.kitchen"}, "den": {}}}
    states = SimpleNamespace(get=lambda eid: {
        "person.alice": SimpleNamespace(attributes={"friendly_name": "Alice A"}),
        "person.bob": None,
    }.get(eid))
    people.hass = SimpleNamespace(data={sensor_mod.DATA_ROOMS: rooms_mod.parse_rooms(block)}, states=states)
    assert people.extra_state_attributes == {
        "people": [], "names": [], "guests": [], "occupancy_sensor": "binary_sensor.kitchen"}
    people._people = ("person.alice", "person.bob")
    assert people.extra_state_attributes["names"] == ["Alice A", "bob"]
    people._guests = ("device_tracker.room_presence_iphone",)
    attrs = people.extra_state_attributes
    assert attrs["names"] == ["Alice A", "bob"]
    assert attrs["people"] == ["person.alice", "person.bob"]
    assert attrs["guests"] == ["device_tracker.room_presence_iphone"]
    assert people.native_value == 2
    people._guests = ()
    people._people = ()
    people.hass = SimpleNamespace(data={}, states=states)
    assert people.extra_state_attributes["occupancy_sensor"] is None
    info = people._attr_device_info
    assert info["identifiers"] == {("unifi_room_presence", "room-area1")}
    assert info["name"] == "Kitchen" and info["suggested_area"] == "Kitchen"
    assert "via_device" not in info


def test_room_occupied_is_on_for_people_or_the_occupancy_sensor():
    binary_mod = _load("binary_sensor")
    rooms_mod = _load("rooms")
    area = SimpleNamespace(id="area1", name="Kitchen")
    occupied = binary_mod.RoomOccupied(_make_hub(), area)
    assert occupied._attr_unique_id == "room-area1-occupied"
    assert occupied._attr_translation_key == "occupied"
    assert occupied._attr_device_info["identifiers"] == {("unifi_room_presence", "room-area1")}
    assert occupied.available is True

    on = {"binary_sensor.kitchen": "on"}
    block = {"rooms": {"kitchen": {"occupancy_sensor": "binary_sensor.kitchen"}, "den": {}}}
    rooms = rooms_mod.parse_rooms(block)

    def hass(sensor_state, data=None):
        return SimpleNamespace(
            data={_load("const").DATA_ROOMS: rooms} if data is None else data,
            states=SimpleNamespace(
                get=lambda eid: None,
                is_state=lambda eid, st: sensor_state.get(eid) == st,
            ),
        )

    occupied.hass = hass({})
    assert occupied.is_on is False
    occupied.hass = hass(on)
    assert occupied.is_on is True
    assert occupied.extra_state_attributes["names"] == "Unknown"
    occupied.hass = hass({"binary_sensor.kitchen": "off"})
    assert occupied.is_on is False
    assert occupied.extra_state_attributes["names"] == "Clear"
    occupied._people = ("person.alice",)
    assert occupied.is_on is True
    assert occupied.extra_state_attributes["names"] == ["alice"]
    assert occupied.extra_state_attributes["people"] == ["person.alice"]
    assert occupied.extra_state_attributes["occupancy_sensor"] == "binary_sensor.kitchen"
    occupied._people = ()
    occupied.hass = hass(on, data={})
    assert occupied.is_on is False
    occupied.hass = hass({})
    occupied._guests = ("device_tracker.room_presence_iphone",)
    assert occupied.is_on is True
    assert occupied.extra_state_attributes["names"] == ["Guest"]
    assert occupied.extra_state_attributes["guests"] == ["device_tracker.room_presence_iphone"]
    assert occupied.extra_state_attributes["people"] == []
    occupied._people = ("person.alice",)
    assert occupied.extra_state_attributes["names"] == ["alice", "Guest"]


def test_guests_in_matches_the_room_without_regard_to_case():
    mod = _load("room_people")
    placed = [("device_tracker.tv", "kitchen"), ("device_tracker.iphone", " Kitchen "), ("device_tracker.pad", "Den")]
    assert mod.guests_in("Kitchen", placed) == ("device_tracker.iphone", "device_tracker.tv")
    assert mod.guests_in("Attic", placed) == ()


def test_occupied_sensor_is_a_room_occupancy_binary_sensor_with_icons():
    import json
    binary_mod = _load("binary_sensor")
    assert binary_mod.RoomOccupied._attr_device_class == binary_mod.BinarySensorDeviceClass.OCCUPANCY
    root = Path(__file__).resolve().parent.parent / "custom_components" / "unifi_room_presence"
    for name in ("strings.json", "translations/en.json"):
        data = json.loads((root / name).read_text())
        assert data["entity"]["binary_sensor"]["occupied"]["name"] == "Occupied"
    icons = json.loads((root / "icons.json").read_text())
    assert icons["entity"]["binary_sensor"]["occupied"]["state"]["on"]


def test_person_for_finds_the_person_listing_the_tracker():
    hub = _make_hub()
    hub.hass = SimpleNamespace(
        states=_FakeStates(
            [
                SimpleNamespace(
                    entity_id="person.alice",
                    attributes={"device_trackers": ["device_tracker.a_phone"]},
                ),
                SimpleNamespace(
                    entity_id="person.bob",
                    attributes={"device_trackers": ["device_tracker.b_phone"]},
                ),
                SimpleNamespace(entity_id="person.guest", attributes={}),
            ]
        )
    )
    assert hub.person_for("device_tracker.b_phone") == "person.bob"
    assert hub.person_for("device_tracker.other") is None
    assert hub.person_for(None) is None


def test_client_device_info_without_data_has_no_name():
    entities = _load("client_entities")
    info = entities.client_device_info(_make_hub(), "aa:bb:cc:dd:ee:ff")
    assert "name" not in info


def test_calibration_defaults():
    number_mod = _load("number")
    const = _load("const")
    mac = "aa:bb:cc:dd:ee:ff"
    hub = _make_hub()
    correction = number_mod.ClientSignalCorrection(hub, mac)
    assert correction.native_value == 0
    assert correction._attr_unique_id == f"{mac}-signal-correction"
    ap = "11:22:33:44:55:66"
    reference = number_mod.ApReferenceSignal(ap)
    exponent = number_mod.ApPathLossExponent(ap)
    assert reference.native_value == const.DEFAULT_REFERENCE_SIGNAL
    assert exponent.native_value == const.DEFAULT_PATH_LOSS_EXPONENT
    assert reference._attr_unique_id != exponent._attr_unique_id


def test_error_mapping():
    flow = _load("config_flow")
    hub_mod = _load("hub")
    assert flow._error_for(hub_mod.AUTH_ERRORS[0]()) == "invalid_auth"
    assert flow._error_for(ValueError("x")) == "unknown"


def test_client_room_sensor_runs_the_finder_end_to_end():
    """The wiring: configuration in hass.data, states, the Room sensor's refresh."""
    import time as _time
    from datetime import datetime

    sensor_mod = _load("sensor")
    rooms_mod = _load("rooms")
    ap_mod = _load("access_points")
    settings_mod = _load("settings")
    people_mod = _load("people")
    sightings_mod = _load("sightings")

    block = {
        "rooms": {
            "hallway": {"occupancy_sensor": "binary_sensor.hall", "must_be_on": True},
            "den": {},
        },
        "access_points": {
            "hallway": {"signal_bands": [
                {"min": -50, "rooms": ["hallway", "den"]},
                {"rooms": ["den"]},
            ]},
        },
    }
    mac = "aa:bb:cc:dd:ee:ff"

    class State:
        def __init__(self, state, attributes=None):
            self.state = state
            self.attributes = attributes or {}
            self.last_changed = datetime.fromtimestamp(_time.time() - 100)
            self.last_updated = datetime.fromtimestamp(_time.time() - 1)

    states = {
        "device_tracker.alice": State(
            "home", {"ap_mac": "11:22", "signal": -45, "radio": "na"}
        ),
        "binary_sensor.hall": State("off"),
    }

    class FakeStates:
        def get(self, entity_id):
            return states.get(entity_id)

        def async_all(self, domain=None):
            return []

    class FakeAreas:
        def async_get_area_by_name(self, name):
            return SimpleNamespace(name=name.title(), id=name) if name else None

    fake_er = SimpleNamespace(async_get=lambda hass: SimpleNamespace())
    fake_ar = SimpleNamespace(async_get=lambda hass: FakeAreas())
    saved = (sensor_mod.ar, sensor_mod.dt_util)
    sensor_mod.ar = fake_ar
    sensor_mod.dt_util = SimpleNamespace(now=lambda: datetime(2026, 12, 7, 12, 0))
    try:
        hub = _make_hub()
        room = sensor_mod.ClientRoom(hub, mac)
        room.hass = SimpleNamespace(
            states=FakeStates(),
            data={
                sensor_mod.DATA_PEOPLE: people_mod.parse_people({}),
                sensor_mod.DATA_SIGHTINGS: sightings_mod.SightingStore(),
                sensor_mod.DATA_ROOMS: rooms_mod.parse_rooms(block),
                sensor_mod.DATA_SETTINGS: settings_mod.parse_settings(block),
                sensor_mod.DATA_ACCESS_POINTS: ap_mod.parse_access_points(block),
            },
        )
        room._tracker_entity_id = lambda: "device_tracker.alice"
        room._find_ap = lambda ap_mac: ("UAP-Hall", "Hallway")
        hub.person_for = lambda tracker_id: None

        assert room._refresh() is True
        # The hallway sensor is off and it must be on, so only the den is left.
        assert (room.native_value, room._result.basis) == ("den", "pruned")
        assert room._result.candidates == ("hallway", "den")
        assert set(room.extra_state_attributes) == {"basis", "confidence"}
        assert room._room_since is not None

        states["binary_sensor.hall"] = State("on")
        assert room._refresh() is True
        assert room.native_value == "hallway" and room._result.basis == "hints"
        assert room._refresh() is False  # nothing changed
    finally:
        sensor_mod.ar, sensor_mod.dt_util = saved


def test_people_icon_follows_the_count():
    import json

    path = Path(__file__).resolve().parent.parent / "custom_components" / "unifi_room_presence" / "icons.json"
    icons = json.loads(path.read_text())
    people = icons["entity"]["sensor"]["people"]
    assert people["default"] == "mdi:account-multiple"
    assert people["range"] == {
        "0": "mdi:account-outline", "1": "mdi:account", "2": "mdi:account-multiple",
    }


# ------------------------------------------------------------ new entities


def _room(entity_cls, hub=None, name="Den", block=None, states=None, now_on=()):
    mod_rooms = _load("rooms")
    area = SimpleNamespace(id="a1", name=name)
    entity = entity_cls(hub or _make_hub(), area)
    rp = _load("room_people")
    # The real area registry is not there: a room's area is not looked up again.
    rp.ar = SimpleNamespace(
        async_get=lambda hass: SimpleNamespace(async_get_area=lambda area_id: None),
        EVENT_AREA_REGISTRY_UPDATED="area_registry_updated",
    )
    on = set(now_on)
    entity.hass = SimpleNamespace(
        data={_load("const").DATA_ROOMS: mod_rooms.parse_rooms(block or {})},
        states=SimpleNamespace(
            get=lambda eid: (states or {}).get(eid),
            is_state=lambda eid, st: st == "on" and eid in on,
            async_all=lambda domain=None: [],
        ),
        is_running=True,
    )
    return entity


def test_room_status_state_and_short_attributes():
    extras = _load("room_extras")
    rooms_mod = _load("rooms")
    block = {"rooms": {
        "den": {"occupancy_sensor": "binary_sensor.den_motion", "must_be_on": True,
                "gated_by": ["stairs", {"room": "hall", "margin": 3}]},
        "empty": {},
        "stairs": {"loiter": True, "single_occupancy": True},
    }}
    cfg = rooms_mod.parse_rooms(block)
    state, attrs = extras.room_status(cfg.get("den"))
    assert state == "configured"
    assert attrs == {
        "must_be_on": True, "loiter": False, "single_occupancy": False,
        "gated_by": ["stairs", "hall"], "occupancy_sensor": "binary_sensor.den_motion",
    }
    assert extras.room_status(cfg.get("empty"))[0] == "defaults"
    assert extras.room_status(cfg.get("stairs"))[1]["loiter"] is True
    assert extras.room_status(None) == ("defaults", {
        "must_be_on": False, "loiter": False, "single_occupancy": False,
        "gated_by": [], "occupancy_sensor": None})


def test_room_status_entity_is_a_disabled_diagnostic_sensor():
    extras = _load("room_extras")
    entity = _room(extras.RoomStatus, block={"rooms": {"den": {"loiter": True}}})
    assert entity._attr_unique_id == "room-a1-status"
    assert entity._attr_entity_registry_enabled_default is False
    assert entity.native_value == "configured"
    assert entity.extra_state_attributes["loiter"] is True
    other = _room(extras.RoomStatus, name="Elsewhere", block={"rooms": {"den": {}}})
    assert other.native_value == "defaults"
    assert entity._is_input({"entity_id": "person.a"}) is False


def test_last_occupied_changes_only_when_the_room_becomes_occupied(monkeypatch=None):
    extras = _load("room_extras")
    stamps = iter(["t1", "t2", "t3"])
    extras.dt_util = SimpleNamespace(utcnow=lambda: next(stamps), parse_datetime=lambda v: v)
    entity = _room(extras.LastOccupied, block={"rooms": {"den": {"occupancy_sensor": "binary_sensor.m"}}})
    assert entity._attr_unique_id == "room-a1-last-occupied"
    assert entity.native_value is None and entity.extra_state_attributes == {}
    on = set()
    entity.hass.states.is_state = lambda eid, st: st == "on" and eid in on
    entity._observations = lambda: []
    entity.hass.states.get = lambda eid: None
    # Starts clear: unknown, nothing set.
    entity._refresh()
    assert entity.native_value is None
    on.add("binary_sensor.m")        # becomes occupied
    entity._refresh()
    assert entity.native_value == "t1"
    entity._refresh()                # still occupied: unchanged
    assert entity.native_value == "t1"
    on.clear()                       # clear: keeps the time
    entity._refresh()
    assert entity.native_value == "t1"
    on.add("binary_sensor.m")        # occupied again
    entity._refresh()
    assert entity.native_value == "t2"


def test_last_occupied_already_occupied_at_start_counts_as_now_unless_restored():
    extras = _load("room_extras")
    extras.dt_util = SimpleNamespace(utcnow=lambda: "now", parse_datetime=lambda v: v)
    block = {"rooms": {"den": {"occupancy_sensor": "binary_sensor.m"}}}
    entity = _room(extras.LastOccupied, block=block, now_on=["binary_sensor.m"])
    entity._observations = lambda: []
    entity._refresh()
    assert entity.native_value == "now"
    restored = _room(extras.LastOccupied, block=block, now_on=["binary_sensor.m"])
    restored._observations = lambda: []
    restored._since = "earlier"
    restored._refresh()
    assert restored.native_value == "earlier"


def test_entered_left_event_fires_for_changes_but_not_the_first_reading():
    event_mod = _load("event")
    entity = _room(event_mod.RoomEnteredLeft)
    assert entity._attr_unique_id == "room-a1-entered-left"
    assert entity._attr_event_types == ["person_entered", "person_left"]
    assert entity.extra_state_attributes == {}
    fired = []
    entity._trigger_event = lambda kind, data=None: fired.append((kind, data["person"]))
    entity._name = lambda person: person
    readings = [("person.a",), ("person.a", "person.b"), ("person.b",), ()]
    entity._observations = lambda: []
    import custom_components.unifi_room_presence.room_people as rp
    saved = rp.occupants
    try:
        seq = iter(readings)
        rp.occupants = lambda area, obs: next(seq)
        entity._refresh()             # first reading, not watching yet: silent
        assert fired == []
        entity._watching = True
        entity._refresh()             # b enters
        entity._refresh()             # a leaves
        entity._refresh()             # b leaves
    finally:
        rp.occupants = saved
    assert fired == [
        ("person_entered", "person.b"),
        ("person_left", "person.a"),
        ("person_left", "person.b"),
    ]


def test_entered_left_is_silent_while_home_assistant_starts():
    event_mod = _load("event")
    entity = _room(event_mod.RoomEnteredLeft)
    entity.hass.is_running = False
    entity._watching = True
    fired = []
    entity._trigger_event = lambda kind, data=None: fired.append(kind)
    import custom_components.unifi_room_presence.room_people as rp
    saved = rp.occupants
    try:
        rp.occupants = lambda area, obs: ("person.a",)
        entity._observations = lambda: []
        entity._refresh()
    finally:
        rp.occupants = saved
    assert fired == []


def _hub_with_aps(devices, clients, trackers=None, raws=None, persons=None):
    hub = _make_hub()
    hub.api.devices = SimpleNamespace(values=lambda: devices.values(), get=devices.get)
    hub.api.clients = SimpleNamespace(values=lambda: clients.values(), get=lambda m: clients.get(m))
    hub.trackers = trackers or {}
    hub.client_raw = lambda mac: (raws or {}).get(mac, {})
    hub.person_for = lambda eid: (persons or {}).get(eid)
    return hub


def test_ap_clients_counts_clients_and_lists_people_and_guests():
    extras = _load("hub_extras")
    devices = {"ap:1": SimpleNamespace(raw={"type": "uap", "mac": "ap:1"}),
               "sw:1": SimpleNamespace(raw={"type": "usw", "mac": "sw:1"})}
    clients = {m: SimpleNamespace(raw={"ap_mac": ap}) for m, ap in
               {"c1": "ap:1", "c2": "ap:1", "c3": "ap:2", "c4": None}.items()}
    trackers = {
        "c1": SimpleNamespace(entity_id="device_tracker.bill", is_connected=True, is_guest=False),
        "c2": SimpleNamespace(entity_id="device_tracker.tv", is_connected=True, is_guest=True),
        "c3": SimpleNamespace(entity_id="device_tracker.far", is_connected=True, is_guest=False),
    }
    raws = {"c1": {"ap_mac": "ap:1"}, "c2": {"ap_mac": "ap:1"}, "c3": {"ap_mac": "ap:2"}}
    hub = _hub_with_aps(devices, clients, trackers, raws, {"device_tracker.bill": "person.bill"})
    assert list(extras.ap_macs(hub)) == ["ap:1"]
    sensor = extras.ApClients(hub, "ap:1")
    sensor.hass = SimpleNamespace(states=SimpleNamespace(get=lambda e: SimpleNamespace(attributes={"friendly_name": "Bill M"})))
    assert sensor._attr_unique_id == "ap:1-clients"
    assert sensor.native_value == 2
    assert sensor.extra_state_attributes == {
        "people": ["person.bill"], "names": ["Bill M"], "guests": ["device_tracker.tv"]}
    assert sensor._attr_device_info["identifiers"] == {("unifi_room_presence", "ap:1")}


def test_ap_status_is_on_only_when_connected_and_adopted():
    extras = _load("hub_extras")
    devices = {"ap:1": SimpleNamespace(raw={"type": "uap", "mac": "ap:1", "state": 1, "adopted": True})}
    hub = _hub_with_aps(devices, {})
    status = extras.ApStatus(hub, "ap:1")
    assert status._attr_unique_id == "ap:1-status"
    assert status.is_on is True
    assert status.extra_state_attributes == {"adopted": True, "state": 1}
    devices["ap:1"].raw.update(state=0)
    assert status.is_on is False
    devices["ap:1"].raw.update(state=1, adopted=False)
    assert status.is_on is False and status.extra_state_attributes["adopted"] is False
    missing = extras.ApStatus(hub, "ap:9")
    assert missing.is_on is False and missing.extra_state_attributes == {"adopted": False, "state": None}


def test_people_not_placed_lists_people_home_without_a_room():
    rp = _load("room_people")
    persons = [
        SimpleNamespace(entity_id="person.a", state="home", attributes={"friendly_name": "A"}),
        SimpleNamespace(entity_id="person.b", state="home", attributes={}),
        SimpleNamespace(entity_id="person.c", state="not_home", attributes={}),
    ]
    saved = rp.person_observations
    try:
        rp.person_observations = lambda hass: [_load("occupants").Observation("person.a", "Den", 80, 0.0)]
        hass = SimpleNamespace(states=SimpleNamespace(async_all=lambda domain=None: persons))
        assert rp.people_not_placed(hass) == ["person.b"]
    finally:
        rp.person_observations = saved


def test_unknown_location_is_a_disabled_diagnostic_sensor():
    extras = _load("hub_extras")
    rp = _load("room_people")
    sensor = extras.UnknownLocation(_make_hub())
    assert sensor._attr_unique_id == "default-unknown-location"
    assert sensor._attr_entity_registry_enabled_default is False
    persons = {"person.b": SimpleNamespace(attributes={"friendly_name": "Bee"})}
    sensor.hass = SimpleNamespace(states=SimpleNamespace(get=lambda e: persons.get(e)))
    saved = extras.people_not_placed
    try:
        extras.people_not_placed = lambda hass: ["person.b"]
        assert sensor.native_value == 1
        assert sensor.extra_state_attributes == {"people": ["person.b"], "names": ["Bee"]}
        assert sensor.available is True
    finally:
        extras.people_not_placed = saved


def test_guests_present_lists_the_guest_device_names():
    binary_mod = _load("binary_sensor")
    hub = _make_hub()
    hub.trackers = {
        "a": SimpleNamespace(is_connected=True, is_guest=True, display_name="iPad"),
        "b": SimpleNamespace(is_connected=True, is_guest=True, display_name="Alexa"),
        "c": SimpleNamespace(is_connected=False, is_guest=True, display_name="Gone"),
        "d": SimpleNamespace(is_connected=True, is_guest=False, display_name="Phone"),
    }
    sensor = binary_mod.GuestsPresent(hub)
    assert sensor.extra_state_attributes == {"devices": ["Alexa", "iPad"]}
    assert sensor.is_on is True


def test_new_platform_and_kinds_are_registered():
    const = _load("const")
    assert "event" in const.PLATFORMS
    assert (const.KIND_ENTERED_LEFT, const.KIND_LAST_OCCUPIED, const.KIND_STATUS) == (
        "entered-left", "last-occupied", "status")
