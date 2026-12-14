"""Pure helpers: guest rules, client filtering and timing.

Nothing here imports Home Assistant or aiounifi, so it can be unit tested on
its own.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

SECONDS_PER_DAY = 86400


def flagged_guest(raw: Mapping[str, Any]) -> bool:
    """Return True if the controller flags the client as a guest.

    Either flag is enough: ``is_guest`` marks the client as a guest and
    ``_is_guest_by_uap`` says the status was assigned by the access point.
    """
    return bool(raw.get("is_guest") or raw.get("_is_guest_by_uap"))


def is_guest(*, flagged: bool, linked: bool, follow_status: bool) -> bool:
    """Decide whether a client counts as a guest.

    * An unlinked tracker (no person uses it) is a guest.
    * A tracker linked to a person is not a guest, unless ``follow_status``
      (Follow Guest Status) is on and the controller flags the client.
    """
    if not linked:
        return True
    return follow_status and flagged


def linked_trackers(values: Iterable[Any]) -> set[str]:
    """Collect tracker entity IDs from person ``device_trackers`` attributes."""
    linked: set[str] = set()
    for value in values:
        if isinstance(value, (list, tuple, set)):
            linked.update(item for item in value if isinstance(item, str))
    return linked


def tracker_problems(
    persons: Mapping[str, Iterable[Any]], trackers: Mapping[str, bool]
) -> tuple[dict[str, list[str]], list[str]]:
    """Find the tracker setups that are probably a mistake.

    ``persons`` maps each person entity to the trackers it lists; ``trackers``
    maps each enabled tracker of this integration to whether the controller
    flags it as a guest. Returns the trackers that two or more people list
    (tracker to people, sorted), and the enabled trackers that nobody lists
    and the controller does not flag: they count as guests, which is
    probably not meant.
    """
    owners: dict[str, list[str]] = {}
    for person, listed in persons.items():
        for tracker in listed if isinstance(listed, (list, tuple, set)) else ():
            if tracker in trackers:
                owners.setdefault(tracker, []).append(person)
    duplicates = {
        tracker: sorted(people) for tracker, people in owners.items() if len(people) > 1
    }
    orphans = sorted(
        tracker for tracker, flagged in trackers.items()
        if not flagged and tracker not in owners
    )
    return duplicates, orphans


def client_allowed(
    raw: Mapping[str, Any], ssid_filter: Iterable[str], track_guests: bool
) -> bool:
    """Return True if a client should be tracked.

    Wired clients are never tracked. An empty SSID filter allows every SSID.
    With ``track_guests`` off, clients the controller flags as guests are
    skipped.
    """
    if raw.get("is_wired"):
        return False
    ssids = set(ssid_filter)
    if ssids and raw.get("essid") not in ssids:
        return False
    if not track_guests and flagged_guest(raw):
        return False
    return True


def seconds_since_seen(raw: Mapping[str, Any], now: float) -> float | None:
    """Return seconds since the client was last seen, or None if never."""
    last_seen = raw.get("last_seen")
    if not isinstance(last_seen, (int, float)) or last_seen <= 0:
        return None
    return max(0.0, now - last_seen)


def within_detection(raw: Mapping[str, Any], now: float, detection_time: int) -> bool:
    """Return True if the client was seen within the detection time."""
    age = seconds_since_seen(raw, now)
    return age is not None and age <= detection_time


def seconds_until_away(
    raw: Mapping[str, Any], now: float, detection_time: int
) -> float | None:
    """Return seconds until the client counts as away, or None if already away."""
    age = seconds_since_seen(raw, now)
    if age is None or age > detection_time:
        return None
    return detection_time - age


def label(raw: Mapping[str, Any], mac: str) -> str:
    """Return the display name: UniFi alias, then host name plus the last 4 of the MAC, then MAC.

    Many clients share a host name (every iPhone reports "iPhone"), so a host
    name alone is not enough to tell two clients apart.
    """
    if name := raw.get("name"):
        return name
    if hostname := raw.get("hostname"):
        suffix = mac.replace(":", "")[-4:]
        return f"{hostname} {suffix}" if suffix else hostname
    return mac


def mac_from_unique_id(unique_id: str) -> str | None:
    """Return the MAC from a tracker unique ID.

    Home Assistant makes the MAC the unique ID of a scanner entity. A
    ``<site>-<mac>`` form is accepted too.
    """
    if not unique_id:
        return None
    mac = unique_id.rsplit("-", 1)[-1]
    return mac if mac.count(":") == 5 else None


def normalize_mac(text: object) -> str | None:
    """Return a MAC as lowercase ``aa:bb:cc:dd:ee:ff``, or None if it is not one.

    Accepts the usual spellings: colons, dashes, dots (``aabb.ccdd.eeff``) or none.
    """
    if not isinstance(text, str):
        return None
    digits = "".join(ch for ch in text.strip().lower() if ch not in ":-. ")
    if len(digits) != 12 or any(ch not in "0123456789abcdef" for ch in digits):
        return None
    return ":".join(digits[i : i + 2] for i in range(0, 12, 2))


def client_unique_id_parts(unique_id: str) -> tuple[str, str] | None:
    """Split a ``<mac>-<kind>`` unique ID of a client entity, else None."""
    mac, sep, kind = (unique_id or "").partition("-")
    if not sep or not kind or mac.count(":") != 5:
        return None
    return mac, kind


def auto_enable_expired(
    ssid: str | None,
    ssids: Iterable[str],
    last_seen: Any,
    now: float,
    days: int,
) -> bool:
    """Return True if a client last seen on an auto-enabled SSID is unseen for ``days``.

    0 days turns the rule off. A client whose last SSID is not known is never
    removed by it.
    """
    if days <= 0 or not ssid or ssid not in set(ssids):
        return False
    return guest_expired(last_seen, now, days)


def guest_expired(last_seen: Any, now: float, days: int) -> bool:
    """Return True if a client has not been seen for more than ``days`` days."""
    if not isinstance(last_seen, (int, float)) or last_seen <= 0:
        return False
    return now - last_seen > days * SECONDS_PER_DAY
