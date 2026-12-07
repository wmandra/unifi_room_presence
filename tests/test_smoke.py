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
    assert trackers[0]._attr_unique_id != trackers[1]._attr_unique_id
    names = {t._attr_device_info["name"] for t in trackers}
    assert names == {"iPhone"}
    connections = {tuple(t._attr_device_info["connections"])[0] for t in trackers}
    assert len(connections) == 2


def test_device_name_prefers_alias_from_known_data():
    tracker_mod = _load("device_tracker")
    mac = "aa:aa:aa:aa:aa:01"
    active = _fake_client({"mac": mac, "hostname": "iPhone"})
    known = _fake_client({"mac": mac, "name": "Bill - iPhone Air"})
    hub = _make_hub(clients={mac: active}, clients_all={mac: known})
    tracker = tracker_mod.ClientTracker(hub, mac)
    assert tracker._attr_device_info["name"] == "Bill - iPhone Air"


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
    assert tracker._attr_entity_registry_enabled_default is True
    assert tracker._attr_unique_id == f"default-{mac}"

    hub = _make_hub()
    tracker = tracker_mod.ClientTracker(hub, mac)
    assert tracker._attr_entity_registry_enabled_default is False


def test_signal_and_rssi_are_unrecorded():
    const = _load("const")
    tracker_mod = _load("device_tracker")
    assert {"signal", "rssi"} <= set(const.UNRECORDED_ATTRIBUTES)
    assert {"signal", "rssi"} <= set(tracker_mod.ClientTracker._unrecorded_attributes)
    # Both are still exposed as attributes while connected.
    assert {"signal", "rssi"} <= set(const.CLIENT_CONNECTED_ATTRIBUTES)


def test_error_mapping():
    flow = _load("config_flow")
    hub_mod = _load("hub")
    assert flow._error_for(hub_mod.AUTH_ERRORS[0]()) == "invalid_auth"
    assert flow._error_for(ValueError("x")) == "unknown"
