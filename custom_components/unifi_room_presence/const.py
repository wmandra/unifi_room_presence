"""Constants for UniFi Room Presence."""

from __future__ import annotations

DOMAIN = "unifi_room_presence"

PLATFORMS = ["binary_sensor", "device_tracker", "event", "image", "number", "sensor"]

# Config entry data
CONF_SITE = "site"

# Options
CONF_SSID_FILTER = "ssid_filter"
CONF_DETECTION_TIME = "detection_time"
CONF_ENABLE_NEW_TRACKERS = "enable_new_trackers"
CONF_TRACK_GUESTS = "track_guests"
CONF_FOLLOW_GUEST_STATUS = "follow_guest_status"
CONF_GUEST_EXPIRY_DAYS = "guest_expiry_days"
CONF_AUTO_ENABLE_SSIDS = "auto_enable_ssids"

DEFAULT_PORT = 443
DEFAULT_VERIFY_SSL = False
DEFAULT_DETECTION_TIME = 120
DEFAULT_ENABLE_NEW_TRACKERS = False
DEFAULT_TRACK_GUESTS = True
DEFAULT_FOLLOW_GUEST_STATUS = False
DEFAULT_GUEST_EXPIRY_DAYS = 14

# Where the per-person configuration is kept, and the action that reloads it.
DATA_PEOPLE = f"{DOMAIN}_people"
DATA_RADIO = f"{DOMAIN}_radio"
DATA_ACCESS_POINTS = f"{DOMAIN}_access_points"
DATA_ROOMS = f"{DOMAIN}_rooms"
DATA_SETTINGS = f"{DOMAIN}_settings"
DATA_SIGHTINGS = f"{DOMAIN}_sightings"
DATA_SIGHTING_CONFIG = f"{DOMAIN}_sighting_config"
DATA_JUST_LOADED = f"{DOMAIN}_just_loaded"
SERVICE_RELOAD = "reload"
SERVICE_REPORT_SIGHTING = "report_sighting"
SERVICE_ENABLE_TRACKER = "enable_tracker"
SIGNAL_SIGHTING = f"{DOMAIN}-sighting"

MANUFACTURER = "Ubiquiti Inc."

# Unique ID kinds of the entities that hang off a client's device. The ID is
# "<mac>-<kind>"; the tracker itself uses the bare MAC.
KIND_ROOM = "room"
KIND_DISTANCE = "distance"
KIND_SIGNAL_CORRECTION = "signal-correction"
KIND_PEOPLE = "people"
KIND_OCCUPIED = "occupied"
KIND_ENTERED_LEFT = "entered-left"
KIND_LAST_OCCUPIED = "last-occupied"
KIND_STATUS = "status"
KIND_ACTIVITY = "activity"
CLIENT_KINDS = (KIND_ROOM, KIND_DISTANCE, KIND_SIGNAL_CORRECTION)

# Defaults for the per access point distance calibration (the macro's "a"
# and "n"): the signal measured one metre from the AP, and how quickly the
# signal falls off with distance.
DEFAULT_REFERENCE_SIGNAL = -40.0
DEFAULT_PATH_LOSS_EXPONENT = 3.0

# Attributes copied from the controller's client data while a client is
# connected. Signal and RSSI change often; they are listed as unrecorded on
# the entity.
CLIENT_CONNECTED_ATTRIBUTES = (
    "ap_mac",
    "authorized",
    "essid",
    "is_11r",
    "is_guest",
    "_is_guest_by_uap",
    "powersave_enabled",
    "qos_policy_applied",
    "radio",
    "radio_proto",
    "rssi",
    "signal",
    "vlan",
)
# Always present, connected or not.
CLIENT_STATIC_ATTRIBUTES = ("mac", "name", "oui")
UNRECORDED_ATTRIBUTES = frozenset({"signal", "rssi"})

# Reconnect backoff for the controller websocket, in seconds.
RETRY_MIN = 5
RETRY_MAX = 300
