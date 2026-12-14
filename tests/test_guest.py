"""Unit tests for the pure helpers (no Home Assistant needed)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_PATH = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "unifi_room_presence"
    / "guest.py"
)
_SPEC = importlib.util.spec_from_file_location("guest", _PATH)
guest = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(guest)


# --- flags -------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ({}, False),
        ({"is_guest": False, "_is_guest_by_uap": False}, False),
        ({"is_guest": True}, True),
        ({"_is_guest_by_uap": True}, True),
        ({"is_guest": True, "_is_guest_by_uap": True}, True),
    ],
)
def test_flagged_guest_either_flag(raw, expected):
    assert guest.flagged_guest(raw) is expected


# --- rules: every combination -------------------------------------------


@pytest.mark.parametrize(
    ("flagged", "linked", "follow", "expected"),
    [
        # Unlinked trackers are always guests.
        (False, False, False, True),
        (True, False, False, True),
        (False, False, True, True),
        (True, False, True, True),
        # Linked: never a guest unless Follow Guest Status is on and flagged.
        (False, True, False, False),
        (True, True, False, False),
        (False, True, True, False),
        (True, True, True, True),
    ],
)
def test_is_guest_rules(flagged, linked, follow, expected):
    assert (
        guest.is_guest(flagged=flagged, linked=linked, follow_status=follow)
        is expected
    )


# --- person links -----------------------------------------------------------


def test_linked_trackers_collects_ids():
    values = [
        ["device_tracker.alice_phone", "device_tracker.alice_watch"],
        None,
        "not a list",
        ("device_tracker.bob_phone", 5, None),
        [],
    ]
    assert guest.linked_trackers(values) == {
        "device_tracker.alice_phone",
        "device_tracker.alice_watch",
        "device_tracker.bob_phone",
    }


def test_linked_trackers_empty():
    assert guest.linked_trackers([]) == set()
    assert guest.linked_trackers([None]) == set()


# --- client filter ----------------------------------------------------------


def test_wired_clients_never_allowed():
    assert not guest.client_allowed({"is_wired": True, "essid": "Home"}, [], True)


def test_empty_ssid_filter_allows_all():
    assert guest.client_allowed({"essid": "Anything"}, [], True)


def test_ssid_filter():
    raw = {"essid": "Home"}
    assert guest.client_allowed(raw, ["Home", "Guest"], True)
    assert not guest.client_allowed(raw, ["Guest"], True)
    assert not guest.client_allowed({}, ["Home"], True)


def test_track_guests_off_skips_flagged():
    assert not guest.client_allowed({"is_guest": True}, [], False)
    assert not guest.client_allowed({"_is_guest_by_uap": True}, [], False)
    assert guest.client_allowed({"is_guest": False}, [], False)
    assert guest.client_allowed({"is_guest": True}, [], True)


# --- detection time ---------------------------------------------------------


def test_within_detection_boundaries():
    raw = {"last_seen": 1000}
    assert guest.within_detection(raw, 1000, 120)
    assert guest.within_detection(raw, 1120, 120)
    assert not guest.within_detection(raw, 1121, 120)


def test_within_detection_missing_last_seen():
    assert not guest.within_detection({}, 1000, 120)
    assert not guest.within_detection({"last_seen": 0}, 1000, 120)
    assert not guest.within_detection({"last_seen": None}, 1000, 120)


def test_clock_skew_does_not_go_negative():
    assert guest.seconds_since_seen({"last_seen": 2000}, 1000) == 0.0


def test_seconds_until_away():
    raw = {"last_seen": 1000}
    assert guest.seconds_until_away(raw, 1000, 120) == 120
    assert guest.seconds_until_away(raw, 1100, 120) == 20
    assert guest.seconds_until_away(raw, 1120, 120) == 0
    assert guest.seconds_until_away(raw, 1121, 120) is None
    assert guest.seconds_until_away({}, 1000, 120) is None


# --- naming and ids ---------------------------------------------------------


def test_label_order():
    assert guest.label({"name": "Alice - iPhone", "hostname": "iPhone"}, "aa") == "Alice - iPhone"
    assert guest.label({"hostname": "iPhone"}, "aa") == "iPhone aa"
    assert (
        guest.label({"hostname": "iPhone"}, "fe:e9:9d:c4:3f:f0") == "iPhone 3ff0"
    )
    assert guest.label({}, "aa:bb:cc:dd:ee:ff") == "aa:bb:cc:dd:ee:ff"
    assert guest.label({"name": ""}, "mac") == "mac"


@pytest.mark.parametrize(
    ("unique_id", "expected"),
    [
        ("aa:bb:cc:dd:ee:ff", "aa:bb:cc:dd:ee:ff"),
        ("default-aa:bb:cc:dd:ee:ff", "aa:bb:cc:dd:ee:ff"),
        ("my-site-name-aa:bb:cc:dd:ee:ff", "aa:bb:cc:dd:ee:ff"),
        ("default-connectivity", None),
        ("nodash", None),
        ("", None),
        ("default-aa:bb:cc", None),
    ],
)
def test_mac_from_unique_id(unique_id, expected):
    assert guest.mac_from_unique_id(unique_id) == expected


@pytest.mark.parametrize(
    ("unique_id", "expected"),
    [
        ("aa:bb:cc:dd:ee:ff-room", ("aa:bb:cc:dd:ee:ff", "room")),
        ("aa:bb:cc:dd:ee:ff-signal-correction", ("aa:bb:cc:dd:ee:ff", "signal-correction")),
        ("aa:bb:cc:dd:ee:ff", None),
        ("default-guest-devices", None),
        ("aa:bb:cc:dd:ee:ff-", None),
        ("", None),
    ],
)
def test_client_unique_id_parts(unique_id, expected):
    assert guest.client_unique_id_parts(unique_id) == expected


# --- expiry -----------------------------------------------------------------


def test_guest_expired():
    day = 86400
    assert not guest.guest_expired(1000, 1000 + 14 * day, 14)
    assert guest.guest_expired(1000, 1000 + 14 * day + 1, 14)
    assert not guest.guest_expired(None, 10**9, 14)
    assert not guest.guest_expired(0, 10**9, 14)


def test_normalize_mac_accepts_the_usual_spellings():
    from custom_components.unifi_room_presence.guest import normalize_mac

    for text in ("AA:BB:CC:DD:EE:FF", "aa-bb-cc-dd-ee-ff", "aabb.ccdd.eeff", "aabbccddeeff", " Aa:bb:cc:dd:ee:ff "):
        assert normalize_mac(text) == "aa:bb:cc:dd:ee:ff"
    for text in ("", "aa:bb:cc", "gg:bb:cc:dd:ee:ff", "aa:bb:cc:dd:ee:ff:00", None, 12):
        assert normalize_mac(text) is None


# --- auto-enabled SSIDs ------------------------------------------------------

DAY = 86400.0


def test_auto_enable_expired_on_the_chosen_ssid():
    now = 100 * DAY
    assert guest.auto_enable_expired("Guest", ["Guest"], now - 8 * DAY, now, 7)
    assert not guest.auto_enable_expired("Guest", ["Guest"], now - 6 * DAY, now, 7)


def test_auto_enable_expired_ignores_other_ssids_and_unknown():
    now = 100 * DAY
    assert not guest.auto_enable_expired("Home", ["Guest"], now - 30 * DAY, now, 7)
    assert not guest.auto_enable_expired(None, ["Guest"], now - 30 * DAY, now, 7)
    assert not guest.auto_enable_expired("Guest", [], now - 30 * DAY, now, 7)


def test_auto_enable_expired_zero_days_is_off():
    now = 100 * DAY
    assert not guest.auto_enable_expired("Guest", ["Guest"], now - 30 * DAY, now, 0)
