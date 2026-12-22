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
        is_running=False,
        states=_FakeStates(
            [
                SimpleNamespace(attributes={"device_trackers": value})
                for value in (persons or [])
            ]
        ),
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
    hub._tracker_warned = set()
    hub._name_issues = set()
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
    assert {t._attr_name for t in trackers} == {"iPhone aa01", "iPhone aa02"}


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
    hub.hass = SimpleNamespace(states=_FakeStates([]), data={})

    tracker = tracker_mod.ClientTracker(hub, mac)
    tracker.entity_id = "device_tracker.alice_phone"
    tracker.hass = hub.hass
    from datetime import datetime

    tracker_mod.dt_util = SimpleNamespace(now=lambda: datetime(2026, 12, 7, 12, 0))

    # Never seen recently: away, static attributes only.
    tracker._recompute()
    assert tracker.is_connected is False
    attrs = tracker.extra_state_attributes
    assert attrs["mac"] == mac
    assert "signal" not in attrs
    assert "staleness" not in attrs
    assert attrs["guest"] is True

    # Seen just now: home, full attributes.
    import time

    raw["last_seen"] = time.time()
    tracker._recompute()
    assert tracker.is_connected is True
    attrs = tracker.extra_state_attributes
    assert attrs["signal"] == -50
    assert attrs["ap_mac"] == "11:22:33:44:55:66"
    assert attrs["staleness"] == "ok"
    assert attrs["_is_guest_by_uap"] is False
    assert "powersave_enabled" not in attrs  # only when the controller reports it
    raw["powersave_enabled"] = True
    assert tracker.extra_state_attributes["powersave_enabled"] is True
    del raw["powersave_enabled"]
    assert tracker.ip_address == "10.0.0.5"

    # Linked to a person: not a guest.
    hub.linked = {"device_tracker.alice_phone"}
    assert tracker.extra_state_attributes["guest"] is False

    # Outside the SSID filter: away.
    hub.entry.options["ssid_filter"] = ["Other"]
    tracker._recompute()
    assert tracker.is_connected is False


def test_tracker_learns_6ghz_capability_from_the_first_6ghz_update():
    import time
    from datetime import datetime

    tracker_mod = _load("device_tracker")
    mac = "aa:bb:cc:dd:ee:ff"
    raw = {
        "mac": mac, "is_wired": False, "essid": "Home", "radio": "na",
        "ap_mac": "11:22:33:44:55:66", "signal": -50, "last_seen": time.time(),
        "hostname": "iPhone",
    }
    hub = _make_hub(clients={mac: _fake_client(raw)})
    hub.hass = SimpleNamespace(states=_FakeStates([]), data={})
    tracker = tracker_mod.ClientTracker(hub, mac)
    tracker.entity_id = "device_tracker.bill_phone"
    tracker.hass = hub.hass
    tracker_mod.dt_util = SimpleNamespace(now=lambda: datetime(2026, 12, 10, 12, 0))

    tracker._recompute()
    assert tracker.six_ghz_capable is False  # the default
    assert tracker.extra_state_attributes["six_ghz_capable"] is False

    raw["radio"] = "6e"
    tracker._recompute()
    assert tracker.six_ghz_capable is True
    assert tracker.extra_state_attributes["six_ghz_capable"] is True

    # Once seen, it stays, whatever the radio is now.
    raw["radio"] = "na"
    tracker._recompute()
    assert tracker.six_ghz_capable is True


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

        # Stale data lowers the confidence by how stale it is.
        seen = sensor_mod.staleness.ClientSeen()
        seen.reset(_time.time())
        hub.trackers = {mac: SimpleNamespace(seen=seen)}
        fresh = room._result.confidence
        seen.signal_changed = _time.time() - 400  # reports keep coming, the signal does not differ
        room._refresh()
        assert room._result.confidence == fresh - 10
        # A signal that has not differed for max_stale_signal seconds is not
        # trusted at all: no room, basis stale; the next evaluation has no room.
        seen.signal_changed = _time.time() - 3000
        room.hass.data[sensor_mod.DATA_SETTINGS] = settings_mod.parse_settings(
            {"settings": {"max_stale_signal": 1800}}
        )
        assert room._refresh() is True
        assert (room.native_value, room._result.basis, room._result.confidence) == (None, "stale", 0)
        # A new signal value makes it a normal client again.
        seen.observe(_time.time(), seen._ap, -60)
        assert room._refresh() is True
        assert room.native_value == "hallway"
        hub.trackers = {}
        room.hass.data[sensor_mod.DATA_SETTINGS] = settings_mod.parse_settings(block)

        # A sighting of the person decides step 0, with its own basis.
        hub.person_for = lambda tracker_id: "person.alice"
        store = room.hass.data[sensor_mod.DATA_SIGHTINGS]
        now = _time.time()
        store.report(
            "person.alice",
            sightings_mod.Sighting("Front Porch", "face", 88, True, now, now + 60),
        )
        assert room._refresh() is True
        assert (room.native_value, room._result.basis, room._result.confidence) == (
            "Front Porch", "face", 88,
        )
        # With log_manual_sightings, a new manual sighting is logged next to what
        # the finder alone says (off by default).
        logged = []
        sensor_mod._LOGGER = SimpleNamespace(info=lambda line: logged.append(line))
        store._items["person.alice"].pop(0)
        store.report(
            "person.alice",
            sightings_mod.Sighting("den", "manual", 100, True, now, now + 60),
        )
        room._refresh()
        assert logged == []
        room.hass.data[sensor_mod.DATA_SETTINGS] = settings_mod.parse_settings(
            {"settings": {**block.get("settings", {}), "log_manual_sightings": True}}
        )
        store._items["person.alice"].pop(0)
        store.report(
            "person.alice",
            sightings_mod.Sighting("den", "manual", 100, True, now + 1, now + 61),
        )
        room._refresh()
        room._refresh()  # the same sighting is logged once
        assert len(logged) == 1
        assert "person=person.alice" in logged[0] and "room=den" in logged[0]
        assert "finder: room=hallway" in logged[0] and "agrees=no" in logged[0]
        assert "signal=" in logged[0]
        store._items["person.alice"].pop(0)
        room.hass.data[sensor_mod.DATA_SETTINGS] = settings_mod.parse_settings(block)
        store.report(
            "person.alice",
            sightings_mod.Sighting("Front Porch", "face", 88, True, now, now + 60),
        )
        room._refresh()

        # A weaker sighting elsewhere changes nothing; once the strong one is
        # gone, it is only a hint, and the den is one of the two rooms left (the
        # hallway sensor is on, which alone would decide the hallway).
        store.report(
            "person.alice",
            sightings_mod.Sighting("den", "face", 30, False, now, now + 60),
        )
        room._refresh()
        assert (room.native_value, room._result.basis) == ("Front Porch", "face")
        store._items["person.alice"].pop(0)
        assert room._refresh() is True
        assert (room.native_value, room._result.basis) == ("den", "hints")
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
        "activity_attribute": None,
    }
    assert extras.room_status(cfg.get("empty"))[0] == "defaults"
    assert extras.room_status(cfg.get("stairs"))[1]["loiter"] is True
    assert extras.room_status(None) == ("defaults", {
        "must_be_on": False, "loiter": False, "single_occupancy": False,
        "gated_by": [], "occupancy_sensor": None, "activity_attribute": None})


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


def test_wlan_clients_counts_wireless_clients_on_the_ssid():
    extras = _load("hub_extras")
    wlans = {
        "w1": SimpleNamespace(raw={"name": "Home", "x_passphrase": "p", "enabled": True}),
    }
    clients = {
        "c1": SimpleNamespace(raw={"essid": "Home"}),
        "c2": SimpleNamespace(raw={"essid": "Home"}),
        "c3": SimpleNamespace(raw={"essid": "IoT"}),
        "c4": SimpleNamespace(raw={"essid": "Home", "is_wired": True}),
        "c5": SimpleNamespace(raw={}),
    }
    hub = _wlan_hub(["Home"], {})
    hub.api.wlans = wlans
    hub.api.clients = SimpleNamespace(values=lambda: clients.values())
    hub.available = True
    hub.controller_id = "ctrl"
    sensor = extras.WlanClients(hub, "w1")
    assert sensor._attr_unique_id == "default-wlan-w1-clients"
    assert sensor._attr_device_info["identifiers"] == {("unifi_room_presence", "default-wlan-w1")}
    assert sensor.native_value == 2
    assert sensor.extra_state_attributes == {"ssid": "Home"}
    assert sensor.available
    del wlans["w1"]  # the controller dropped the WLAN
    assert not sensor.available and sensor.native_value is None
    wlans["w1"] = SimpleNamespace(raw={"name": "Home"})
    hub.available = False
    assert not sensor.available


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


def test_ap_entities_are_unavailable_when_the_controller_no_longer_lists_the_ap():
    extras = _load("hub_extras")
    devices = {"ap:1": SimpleNamespace(raw={"type": "uap", "mac": "ap:1"})}
    hub = _hub_with_aps(devices, {})
    hub.available = True
    clients = extras.ApClients(hub, "ap:1")
    status = extras.ApStatus(hub, "ap:1")
    assert clients.available and status.available
    del devices["ap:1"]  # forgotten in the controller
    assert not clients.available and not status.available
    devices["ap:1"] = SimpleNamespace(raw={"type": "uap", "mac": "ap:1"})  # adopted again
    assert clients.available and status.available
    hub.available = False  # controller unreachable
    assert not clients.available and not status.available


def test_an_access_point_device_is_removable_only_when_the_controller_dropped_it():
    extras = _load("hub_extras")
    live = "aa:bb:cc:dd:ee:01"
    gone = "aa:bb:cc:dd:ee:02"
    devices = {live: SimpleNamespace(raw={"type": "uap", "mac": live})}
    hub = _hub_with_aps(devices, {})
    hub.available = True

    def device(identifiers=(), connections=()):
        return SimpleNamespace(identifiers=set(identifiers), connections=set(connections))

    assert extras.ap_device_removable(hub, device([("unifi_room_presence", gone)]))
    assert extras.ap_device_removable(hub, device([("unifi_room_presence", gone.upper())]))
    assert not extras.ap_device_removable(hub, device([("unifi_room_presence", live)]))
    assert not extras.ap_device_removable(hub, device([("unifi_room_presence", live.upper())]))
    # Rooms, WLANs, the controller and clients are not access points.
    assert not extras.ap_device_removable(hub, device([("unifi_room_presence", "default-wlan-abc")]))
    assert not extras.ap_device_removable(hub, device([("unifi_room_presence", "den")]))
    assert not extras.ap_device_removable(hub, device([("unifi_room_presence", "default")]))
    assert not extras.ap_device_removable(hub, device(connections=[("mac", gone)]))
    assert not extras.ap_device_removable(hub, device([("other_domain", gone)]))
    # Nothing is offered while the controller cannot be reached.
    hub.available = False
    assert not extras.ap_device_removable(hub, device([("unifi_room_presence", gone)]))


def test_the_remove_device_handler_accepts_a_dropped_access_point():
    import asyncio

    init = _load("__init__")
    gone = "aa:bb:cc:dd:ee:02"
    live = "aa:bb:cc:dd:ee:01"
    devices = {live: SimpleNamespace(raw={"type": "uap", "mac": live})}
    hub = _hub_with_aps(devices, {})
    hub.available = True
    hub.site = "default"
    entry = SimpleNamespace(runtime_data=hub)

    def device(mac):
        return SimpleNamespace(identifiers={("unifi_room_presence", mac)}, connections=set())

    saved = init.enabled_tracker_macs
    init.enabled_tracker_macs = lambda hass, entry: set()
    try:
        assert asyncio.run(init.async_remove_config_entry_device(None, entry, device(gone)))
        assert not asyncio.run(init.async_remove_config_entry_device(None, entry, device(live)))
        assert not asyncio.run(
            init.async_remove_config_entry_device(None, SimpleNamespace(runtime_data=None), device(gone))
        )
    finally:
        init.enabled_tracker_macs = saved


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


# ------------------------------------------------------- tracker mistakes


def test_tracker_problems_finds_a_tracker_on_two_people_and_an_unlinked_one():
    guest_mod = _load("guest")
    persons = {
        "person.bill": ["device_tracker.bill_phone", "device_tracker.ios_bill"],
        "person.chase": ["device_tracker.bill_phone", "device_tracker.chase_phone"],
        "person.empty": None,
    }
    trackers = {
        "device_tracker.bill_phone": False,
        "device_tracker.chase_phone": False,
        "device_tracker.tv": False,      # nobody, not flagged: probably a mistake
        "device_tracker.visitor": True,  # nobody, flagged by the controller: a real guest
    }
    duplicates, orphans = guest_mod.tracker_problems(persons, trackers)
    assert duplicates == {"device_tracker.bill_phone": ["person.bill", "person.chase"]}
    assert orphans == ["device_tracker.tv"]  # ios_bill is not one of ours


def test_tracker_problems_is_empty_for_a_clean_setup():
    guest_mod = _load("guest")
    assert guest_mod.tracker_problems(
        {"person.a": ["device_tracker.a"]}, {"device_tracker.a": False}
    ) == ({}, [])
    assert guest_mod.tracker_problems({}, {}) == ({}, [])


def _hub_with_trackers(persons, macs):
    hub = _make_hub(
        clients={mac: _fake_client(raw) for mac, (_, raw) in macs.items()}
    )
    hub.hass = SimpleNamespace(
        is_running=True,
        states=_FakeStates(
            [
                SimpleNamespace(entity_id=name, attributes={"device_trackers": listed})
                for name, listed in persons.items()
            ]
        ),
    )
    hub.trackers = {
        mac: SimpleNamespace(entity_id=entity) for mac, (entity, _) in macs.items()
    }
    return hub


def test_hub_warns_once_about_a_tracker_on_two_people_and_again_if_it_returns(caplog):
    import logging

    persons = {
        "person.bill": ["device_tracker.bill_phone"],
        "person.chase": ["device_tracker.bill_phone"],
    }
    macs = {"aa:aa": ("device_tracker.bill_phone", {"mac": "aa:aa"})}
    hub = _hub_with_trackers(persons, macs)
    with caplog.at_level(logging.WARNING):
        hub._check_trackers()
        hub._check_trackers()
    texts = [r.getMessage() for r in caplog.records]
    assert len(texts) == 1
    assert "device_tracker.bill_phone" in texts[0] and "person.bill" in texts[0]
    assert "person.chase" in texts[0]
    # Fixed: nothing is logged and the mistake is forgotten ...
    persons["person.chase"] = []
    hub.hass.states._states[1].attributes["device_trackers"] = []
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        hub._check_trackers()
    assert caplog.records == []
    # ... so it is reported again if it comes back.
    hub.hass.states._states[1].attributes["device_trackers"] = ["device_tracker.bill_phone"]
    with caplog.at_level(logging.WARNING):
        hub._check_trackers()
    assert len(caplog.records) == 1


def test_hub_warns_about_an_enabled_tracker_nobody_uses_unless_the_controller_flags_it(caplog):
    import logging

    macs = {
        "aa:aa": ("device_tracker.tv", {"mac": "aa:aa"}),
        "bb:bb": ("device_tracker.visitor", {"mac": "bb:bb", "is_guest": True}),
    }
    hub = _hub_with_trackers({"person.bill": []}, macs)
    with caplog.at_level(logging.WARNING):
        hub._check_trackers()
    texts = [r.getMessage() for r in caplog.records]
    assert len(texts) == 1
    assert "device_tracker.tv" in texts[0] and "counts as a guest" in texts[0]


def test_person_changes_only_check_trackers_once_home_assistant_is_running(caplog):
    import logging

    macs = {"aa:aa": ("device_tracker.tv", {"mac": "aa:aa"})}
    hub = _hub_with_trackers({}, macs)
    hub.hass.is_running = False
    hub.hass.states = _FakeStates([])
    with caplog.at_level(logging.WARNING):
        hub._refresh_linked()
    assert caplog.records == []  # still starting: the persons may not be loaded
    hub.hass.is_running = True
    with caplog.at_level(logging.WARNING):
        hub._refresh_linked()
    assert len(caplog.records) == 1


# --------------------------------------------------------- plural guests


def test_occupied_names_read_guests_for_more_than_one_guest_device():
    binary_mod = _load("binary_sensor")
    occupied = binary_mod.RoomOccupied.__new__(binary_mod.RoomOccupied)
    occupied._people = ()
    occupied._guests = ("device_tracker.a", "device_tracker.b")
    occupied.hass = SimpleNamespace(
        states=SimpleNamespace(get=lambda e: None, is_state=lambda e, s: False),
        data={},
    )
    occupied._area_name = "Den"
    assert occupied.extra_state_attributes["names"] == ["Guests"]
    occupied._people = ("person.alice",)
    assert occupied.extra_state_attributes["names"] == ["alice", "Guests"]
    occupied._guests = ("device_tracker.a",)
    assert occupied.extra_state_attributes["names"] == ["alice", "Guest"]


# ------------------------------------------- a room's own occupancy sensor


def _occupied_with_sensor(sensor, entity_id="binary_sensor.room_presence_den_occupied"):
    binary_mod = _load("binary_sensor")
    rooms_mod = _load("rooms")
    const = _load("const")
    occupied = binary_mod.RoomOccupied.__new__(binary_mod.RoomOccupied)
    occupied._people = ()
    occupied._guests = ()
    occupied._area_name = "Den"
    occupied.entity_id = entity_id
    block = {"rooms": {"Den": {"occupancy_sensor": sensor}}}
    on = {sensor: "on", entity_id: "on"}
    occupied.hass = SimpleNamespace(
        data={const.DATA_ROOMS: rooms_mod.parse_rooms(block, lambda *a, **k: None)},
        states=SimpleNamespace(is_state=lambda e, s: on.get(e) == s),
    )
    return occupied


def test_a_room_whose_occupancy_sensor_is_its_own_occupied_sensor_ignores_it_and_logs_once(caplog):
    import logging

    own = "binary_sensor.room_presence_den_occupied"
    occupied = _occupied_with_sensor(own)
    with caplog.at_level(logging.ERROR):
        assert occupied._sensor_on() is False
        assert occupied.is_on is False  # it would otherwise hold itself on
        assert occupied._sensor_on() is False
    assert len(caplog.records) == 1
    assert own in caplog.records[0].getMessage()
    assert occupied.extra_state_attributes["names"] == "Clear"


def test_another_occupancy_sensor_still_works():
    occupied = _occupied_with_sensor("binary_sensor.den_motion")
    assert occupied._sensor_on() is True
    assert occupied.is_on is True
    assert occupied.extra_state_attributes["names"] == "Unknown"


def test_a_room_does_not_follow_its_own_occupied_sensor_as_an_input():
    own = "binary_sensor.room_presence_den_occupied"
    occupied = _occupied_with_sensor(own)
    assert occupied._is_input({"entity_id": own}) is False
    other = _occupied_with_sensor("binary_sensor.den_motion")
    assert other._is_input({"entity_id": "binary_sensor.den_motion"}) is True


# ------------------------------- the path from a guest tracker to its room


def _registry(entries):
    """A fake entity registry: entity id -> SimpleNamespace(...)."""
    return SimpleNamespace(
        async_get=lambda eid: entries.get(eid),
        entries=entries,
    )


def _patch_room_people(mod, registry, states):
    class _States:
        def get(self, entity_id):
            return states.get(entity_id)

    mod.er = SimpleNamespace(
        async_get=lambda hass: registry,
        async_entries_for_device=lambda reg, device_id: [
            e for e in reg.entries.values() if e.device_id == device_id
        ],
    )
    return SimpleNamespace(states=_States())


def _entry(entity_id, domain, platform, unique_id, device_id):
    return SimpleNamespace(
        entity_id=entity_id, domain=domain, platform=platform,
        unique_id=unique_id, device_id=device_id,
    )


def test_tracker_room_state_follows_the_tracker_to_its_device_and_room_sensor():
    mod = _load("room_people")
    saved = mod.er
    try:
        entries = {
            "device_tracker.tv": _entry("device_tracker.tv", "device_tracker", "unifi_room_presence", "aa:aa", "dev1"),
            "sensor.tv_room": _entry("sensor.tv_room", "sensor", "unifi_room_presence", "aa:aa-room", "dev1"),
            "sensor.tv_distance": _entry("sensor.tv_distance", "sensor", "unifi_room_presence", "aa:aa-distance", "dev1"),
            "device_tracker.other": _entry("device_tracker.other", "device_tracker", "other_platform", "x", "dev2"),
            "device_tracker.nodev": _entry("device_tracker.nodev", "device_tracker", "unifi_room_presence", "bb:bb", None),
        }
        state = SimpleNamespace(state="Den", attributes={"confidence": 80})
        hass = _patch_room_people(mod, _registry(entries), {"sensor.tv_room": state})
        assert mod._tracker_room_state(hass, "device_tracker.tv") is state
        # Not ours, not registered, or without a device: nothing.
        assert mod._tracker_room_state(hass, "device_tracker.other") is None
        assert mod._tracker_room_state(hass, "device_tracker.unknown") is None
        assert mod._tracker_room_state(hass, "device_tracker.nodev") is None
        # A Room sensor that is unknown or unavailable, or has no state yet, is skipped.
        for bad in ("unknown", "unavailable"):
            hass = _patch_room_people(
                mod, _registry(entries), {"sensor.tv_room": SimpleNamespace(state=bad, attributes={})}
            )
            assert mod._tracker_room_state(hass, "device_tracker.tv") is None
        hass = _patch_room_people(mod, _registry(entries), {})
        assert mod._tracker_room_state(hass, "device_tracker.tv") is None
    finally:
        mod.er = saved


def test_guest_rooms_lists_connected_guests_that_have_a_room():
    mod = _load("room_people")
    saved = mod.er
    try:
        entries = {}
        states = {}
        trackers = {}

        def add(name, connected, guest, room):
            tid = f"device_tracker.{name}"
            entries[tid] = _entry(tid, "device_tracker", "unifi_room_presence", name, f"dev_{name}")
            sid = f"sensor.{name}_room"
            entries[sid] = _entry(sid, "sensor", "unifi_room_presence", f"{name}-room", f"dev_{name}")
            if room is not None:
                states[sid] = SimpleNamespace(state=room, attributes={})
            trackers[name] = SimpleNamespace(entity_id=tid, is_connected=connected, is_guest=guest)

        add("pad", True, True, "Den")            # a guest in the den
        add("tv", True, True, "Kitchen")
        add("away", False, True, "Den")          # not connected
        add("phone", True, False, "Den")         # a person's phone, not a guest
        add("lost", True, True, None)            # a guest with no room yet
        hass = _patch_room_people(mod, _registry(entries), states)
        hub = SimpleNamespace(trackers=trackers)
        assert sorted(mod.guest_rooms(hass, hub)) == [
            ("device_tracker.pad", "Den"),
            ("device_tracker.tv", "Kitchen"),
        ]
        assert mod.guest_rooms(hass, SimpleNamespace(trackers={})) == []
    finally:
        mod.er = saved


# ------------------------------------------------- 2026.12 device info


def test_a_tracker_carries_its_device_info_and_the_info_is_built_in_one_go():
    tracker_mod = _load("device_tracker")
    mac = "aa:bb:cc:dd:ee:ff"
    hub = _make_hub(clients={mac: _fake_client({"mac": mac, "name": "Alice - iPhone"})})
    tracker = tracker_mod.ClientTracker(hub, mac)
    info = tracker._attr_device_info
    assert info["name"] == "Alice - iPhone"
    assert info["via_device"] == ("unifi_room_presence", "ctrl")
    (connection,) = info["connections"]
    assert connection[1] == mac
    # A client the controller does not know has no name.
    bare = tracker_mod.ClientTracker(_make_hub(), mac)._attr_device_info
    assert "name" not in bare


def test_every_event_filter_is_a_method_marked_as_a_callback():
    """Home Assistant refuses an event_filter that is not a callback; the stand-ins hide that."""
    import ast

    pkg = ROOT / "custom_components" / "unifi_room_presence"
    problems = []
    for path in sorted(pkg.glob("*.py")):
        tree = ast.parse(path.read_text())
        methods = {}
        for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
            for fn in (n for n in cls.body if isinstance(n, ast.FunctionDef)):
                methods[(cls.name, fn.name)] = fn
        for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
            for call in (n for n in ast.walk(cls) if isinstance(n, ast.Call)):
                for kw in call.keywords:
                    if kw.arg != "event_filter":
                        continue
                    target = kw.value
                    if not (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == "self"):
                        problems.append(f"{path.name}: event_filter is not a self method")
                        continue
                    # The method may come from a base class of this module.
                    candidates = [fn for (c, name), fn in methods.items() if name == target.attr]
                    marked = any(
                        any(getattr(d, "id", None) == "callback" for d in fn.decorator_list)
                        for fn in candidates
                    )
                    if not marked:
                        problems.append(f"{path.name}: {target.attr} is not decorated with @callback")
    assert problems == []


def _wlan_hub(ssid_filter, wlans):
    return SimpleNamespace(
        site="default",
        ssid_filter=ssid_filter,
        api=SimpleNamespace(
            wlans={k: SimpleNamespace(raw=v) for k, v in wlans.items()}
        ),
    )


def test_only_guest_or_filtered_wlans_are_wanted():
    image = _load("image")
    guest = {"name": "Guest", "x_passphrase": "p", "is_guest": True}
    home = {"name": "Home", "x_passphrase": "p"}
    iot = {"name": "IoT", "x_passphrase": "p"}
    open_net = {"name": "Open", "is_guest": True}
    hub = _wlan_hub(["Home"], {})
    assert image.wlan_wanted(hub, guest)
    assert image.wlan_wanted(hub, home)
    assert not image.wlan_wanted(hub, iot)
    assert not image.wlan_wanted(hub, open_net)


def test_disabled_wlans_are_not_wanted():
    image = _load("image")
    hub = _wlan_hub(["Home"], {})
    assert image.wlan_wanted(hub, {"name": "Home", "x_passphrase": "p", "enabled": True})
    assert not image.wlan_wanted(hub, {"name": "Home", "x_passphrase": "p", "enabled": False})
    assert not image.wlan_wanted(
        hub, {"name": "Guest", "x_passphrase": "p", "is_guest": True, "enabled": False}
    )


def test_unwanted_wlan_device_is_removable_and_others_are_not():
    image = _load("image")
    hub = _wlan_hub(
        [],
        {
            "a": {"name": "Guest", "x_passphrase": "p", "is_guest": True},
            "b": {"name": "IoT", "x_passphrase": "p"},
        },
    )

    def device(ident):
        return SimpleNamespace(identifiers={("unifi_room_presence", ident)})

    assert not image.wlan_device_removable(hub, device("default-wlan-a"))
    assert image.wlan_device_removable(hub, device("default-wlan-b"))
    assert image.wlan_device_removable(hub, device("default-wlan-gone"))
    assert not image.wlan_device_removable(hub, device("room-xyz"))


def test_the_tracker_tells_how_stale_its_data_is():
    import time
    from datetime import datetime

    tracker_mod = _load("device_tracker")
    mac = "aa:bb:cc:dd:ee:ff"
    now = time.time()
    raw = {"mac": mac, "ap_mac": "ap1", "signal": -50, "last_seen": now}
    hub = _make_hub(clients={mac: _fake_client(raw)})
    hub.hass = SimpleNamespace(states=_FakeStates([]), data={})
    tracker = tracker_mod.ClientTracker(hub, mac)
    tracker.hass = hub.hass
    tracker_mod.dt_util = SimpleNamespace(now=lambda: datetime(2026, 12, 7, 12, 0))
    writes = []
    tracker.async_write_ha_state = lambda: writes.append(1)

    tracker._recompute()  # newly connected: everything starts as new
    assert tracker.is_connected and tracker.extra_state_attributes["staleness"] == "ok"
    assert tracker.seen.report == tracker.seen.signal_changed == tracker.seen.ap_changed

    # No report for longer than stale_update_after (90 s).
    tracker.seen.report = now - 100
    tracker.seen.signal_changed = tracker.seen.ap_changed = now - 100
    assert tracker.extra_state_attributes["staleness"] == "stale update"
    # Reports come, the values do not change: stale signal (after 300 s).
    tracker.seen.report = now
    tracker.seen.signal_changed = now - 400
    assert tracker.extra_state_attributes["staleness"] == "stale signal"
    # A report with a different signal or AP restarts only that time.
    tracker.seen.observe_raw(now + 1, {"ap_mac": "ap1", "signal": -61})
    assert tracker.seen.signal_changed == now + 1 and tracker.seen.ap_changed != now + 1
    assert tracker.extra_state_attributes["staleness"] == "ok"

    # The state is written again only when the word changes.
    tracker._staleness = "ok"
    tracker._check_staleness()
    assert writes == []
    tracker.seen.report = now - 100
    tracker._check_staleness()
    assert writes == [1]


def _registry_entry(entity_id, disabled_by, device_id):
    return SimpleNamespace(
        entity_id=entity_id, disabled_by=disabled_by, device_id=device_id
    )


def test_entities_disabled_by_an_enabled_device_are_found():
    ce = _load("client_entities")
    entries = [
        _registry_entry("sensor.a_room", "device", "dev-on"),
        _registry_entry("number.a_correction", "device", "dev-on"),
        _registry_entry("sensor.b_room", "device", "dev-off"),
        _registry_entry("device_tracker.c", "user", "dev-on"),
        _registry_entry("sensor.d", None, "dev-on"),
        _registry_entry("sensor.e", "device", None),
        _registry_entry("sensor.f", "device", "dev-gone"),
    ]
    enabled = {"dev-on"}
    assert ce.stuck_entity_ids(entries, lambda device_id: device_id in enabled) == [
        "sensor.a_room",
        "number.a_correction",
    ]
    assert ce.stuck_entity_ids([], lambda device_id: True) == []


def test_a_client_device_is_removable_only_without_an_enabled_tracker():
    ce = _load("client_entities")
    original = ce.CONNECTION_NETWORK_MAC
    ce.CONNECTION_NETWORK_MAC = "mac"
    try:

        def device(connections=(), identifiers=()):
            return SimpleNamespace(
                connections=set(connections), identifiers=set(identifiers)
            )

        laptop = device(connections=[("mac", "aa:bb:cc:dd:ee:01")])
        assert ce.client_device_removable(laptop, set())
        assert ce.client_device_removable(laptop, {"aa:bb:cc:dd:ee:02"})
        assert not ce.client_device_removable(laptop, {"AA:BB:CC:DD:EE:01"})
        # The integration's own devices are never client devices.
        ap = device(
            connections=[("mac", "aa:bb:cc:dd:ee:03")],
            identifiers=[("unifi_room_presence", "aa:bb:cc:dd:ee:03")],
        )
        assert not ce.client_device_removable(ap, set())
        room = device(identifiers=[("unifi_room_presence", "room-xyz")])
        assert not ce.client_device_removable(room, set())
        assert not ce.client_device_removable(device(), set())
        other = device(connections=[("zigbee", "aa:bb:cc:dd:ee:01")])
        assert not ce.client_device_removable(other, set())
    finally:
        ce.CONNECTION_NETWORK_MAC = original


def test_throttle_keeps_the_room_between_runs_and_runs_when_due():
    """A quiet client is not re-evaluated on every trigger (throttle.py, sensor.py)."""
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
            "hallway": {"signal_bands": [{"min": -50, "rooms": ["hallway", "den"]}, {"rooms": ["den"]}]},
        },
    }
    mac = "aa:bb:cc:dd:ee:ff"

    class State:
        def __init__(self, state, attributes=None):
            self.state, self.attributes = state, attributes or {}
            self.last_changed = datetime.fromtimestamp(_time.time() - 100)
            self.last_updated = datetime.fromtimestamp(_time.time() - 1)

    states = {
        "device_tracker.alice": State("home", {"ap_mac": "11:22", "signal": -45, "radio": "na"}),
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

    later = []
    saved = (sensor_mod.ar, sensor_mod.dt_util, sensor_mod.async_call_later)
    sensor_mod.ar = SimpleNamespace(async_get=lambda hass: FakeAreas())
    sensor_mod.dt_util = SimpleNamespace(now=lambda: datetime(2026, 12, 7, 12, 0))
    sensor_mod.async_call_later = lambda hass, delay, cb: later.append(delay) or (lambda: None)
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
        room.async_write_ha_state = lambda: None
        hub.person_for = lambda tracker_id: None
        now = _time.time()
        seen = sensor_mod.staleness.ClientSeen()
        seen.reset(now - 200, "11:22", -45, "na")  # nothing has moved for 200 s
        hub.trackers = {mac: SimpleNamespace(seen=seen, entity_id="device_tracker.alice")}

        # The hallway sensor is off: den. The first run.
        room._on_change()
        assert room.native_value == "den"
        # Someone else's walk turns the hallway sensor on. The client has not
        # moved for 200 s (interval 30 s) and ran 5 s ago: the room is kept.
        states["binary_sensor.hall"] = State("on")
        room._last_run = now - 5
        room._throttled()
        assert room.native_value == "den"
        assert later and 24 < later[-1] < 26.5  # one run put off to 30 s after the last
        # When the interval is up, the finder runs and sees the sensor.
        room._last_run = now - 40
        room._throttled()
        assert room.native_value == "hallway"
        # A new signal value (moved) runs it at once, whatever the interval.
        states["binary_sensor.hall"] = State("off")
        room._last_run = now - 1
        seen.observe(now, "11:22", -60, radio="na", delta=3)
        room._on_tracker()
        assert room.native_value == "den"
        # The same values again: just moved, so every trigger still runs it
        # (the throttle starts after the first step, 60 s).
        states["binary_sensor.hall"] = State("on")
        seen.observe(now + 1, "11:22", -60, radio="na", delta=3)
        room._on_tracker()
        assert room.native_value == "hallway"
        # Lost evidence: held in the hallway, its sensor goes off. A fresh
        # signal runs the finder; a stale one leaves the client unknown.
        seen.moved = now - 200
        room._moved_mark = seen.moved
        room._last_run = now - 40
        room._throttled()
        assert room.native_value == "hallway"
        states["binary_sensor.hall"] = State("off")
        room._last_run = now - 1
        room._throttled()
        assert room.native_value == "den"
        states["binary_sensor.hall"] = State("on")
        room._last_run = now - 40
        room._throttled()
        assert room.native_value == "hallway"
        states["binary_sensor.hall"] = State("off")
        seen.signal_changed = now - 400  # stale signal
        room._last_run = now - 1
        room._throttled()
        assert room.native_value is None and room._result.basis == "stale"
    finally:
        sensor_mod.ar, sensor_mod.dt_util, sensor_mod.async_call_later = saved


def test_room_activity_is_the_attribute_of_the_occupancy_sensor_and_unknown_when_missing():
    extras = _load("room_extras")
    block = {"rooms": {"den": {"occupancy_sensor": "binary_sensor.den", "activity_attribute": "current_activity"}}}
    states = {"binary_sensor.den": SimpleNamespace(attributes={"current_activity": "Watching TV"})}
    entity = _room(extras.RoomActivity, block=block, states=states)
    assert entity._attr_unique_id == "room-a1-activity"
    assert entity.native_value == "Watching TV"
    assert entity.extra_state_attributes == {"occupancy_sensor": "binary_sensor.den", "attribute": "current_activity"}
    states["binary_sensor.den"] = SimpleNamespace(attributes={"current_activity": " "})
    assert entity.native_value is None                  # empty
    states["binary_sensor.den"] = SimpleNamespace(attributes={})
    assert entity.native_value is None                  # attribute missing
    del states["binary_sensor.den"]
    assert entity.native_value is None                  # sensor missing
    # a change of the occupancy sensor (its attributes included) is an input
    assert entity._is_input({"entity_id": "binary_sensor.den"}) is True
    assert entity._is_input({"entity_id": "binary_sensor.other"}) is False
    # configuration without the option: no value
    other = _room(extras.RoomActivity, block={"rooms": {"den": {"occupancy_sensor": "binary_sensor.den"}}},
                  states={"binary_sensor.den": SimpleNamespace(attributes={"current_activity": "x"})})
    assert other.native_value is None


def test_only_rooms_with_an_activity_attribute_get_the_activity_sensor():
    rp = _load("room_people")
    mod_rooms = _load("rooms")
    const = _load("const")
    areas = {"Den": SimpleNamespace(id="a1", name="Den"), "Hall": SimpleNamespace(id="a2", name="Hall")}
    made, removed = [], []
    rp.ar = SimpleNamespace(
        async_get=lambda hass: SimpleNamespace(async_get_area_by_name=lambda n: next(
            (a for a in areas.values() if a.name.casefold() == n.casefold()), None)),
        EVENT_AREA_REGISTRY_UPDATED="area_registry_updated",
    )
    rp.er = SimpleNamespace(
        async_get=lambda hass: SimpleNamespace(async_remove=removed.append),
        async_entries_for_config_entry=lambda registry, entry_id: [],
        async_entries_for_device=lambda registry, device_id: [],
    )
    rp.dr = SimpleNamespace(async_get=lambda hass: SimpleNamespace(async_remove_device=lambda d: None))
    rp.async_dispatcher_connect = lambda hass, signal, target: (lambda: None)
    block = {"rooms": {
        "den": {"occupancy_sensor": "binary_sensor.den", "activity_attribute": "current_activity"},
        "hall": {"occupancy_sensor": "binary_sensor.hall"},
    }}
    hass = SimpleNamespace(
        data={const.DATA_ROOMS: mod_rooms.parse_rooms(block)},
        bus=SimpleNamespace(async_listen=lambda *a, **k: (lambda: None)),
    )
    entry = SimpleNamespace(entry_id="e", async_on_unload=lambda f: None)
    hub = SimpleNamespace(signal_config="cfg")
    rp.async_setup_room_entities(
        hass, entry, hub, lambda entities: made.extend(entities), "sensor", "activity",
        lambda hub, area: SimpleNamespace(area_id=area.id, name=area.name),
        include=lambda room: bool(room.activity_attribute),
    )
    assert [e.name for e in made] == ["Den"]
