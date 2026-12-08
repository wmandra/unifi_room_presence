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
