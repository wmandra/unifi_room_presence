# UniFi Room Presence

A Home Assistant integration that connects to a UniFi Network controller and gives Home Assistant what it needs to work out which room a person is in: a device tracker for every wireless client with the access point, signal strength and band it is using, a device for every access point so each one can be assigned to an area, and a QR code for joining a WLAN.

It talks to the controller directly through [aiounifi](https://github.com/Kane610/aiounifi) and is meant to replace the core UniFi Network integration for people who use it mostly for device trackers.

> **Status:** early version (0.1). It is written against aiounifi 96 and Home Assistant 2026.10 and has been tested with stand-ins for Home Assistant, not yet on a live controller. Please report anything that does not behave.

## Why

The core integration's device trackers expose few attributes, and no new ones are being added. Room-level presence needs the access point a client is attached to and its signal strength. This integration provides them as attributes of the tracker, and keeps the frequently changing ones (signal and RSSI) out of the recorder history.

## What it creates

**Controller device** (one per site)
- A *Controller connection* diagnostic binary sensor.
- *Guests present* (binary sensor) and *Guest devices* (sensor: the number of guest devices at home, with their names as an attribute). Only when guest tracking is on.

**Access point devices** (one per access point)
- Named after the access point, with its MAC address as a connection, model and firmware. Assign each one to an area in Home Assistant. Two calibration numbers for the distance estimate: *Reference signal at 1 m* (dBm, default -40) and *Path loss exponent* (default 3.0).

**WLAN devices** (one per WLAN with a passphrase)
- A *QR code* image entity that guests can scan to join. It starts enabled for WLANs the controller marks as guest networks and disabled for the others.

**Client devices and trackers** (one per wireless client)
- A `device_tracker` entity per client, **disabled by default**. Enable the ones you want in the entity settings and link them to a person. The client's device, named after its alias in the controller, is created when the tracker is enabled. Home or not home follows the controller, with a configurable detection time.
- While the client is connected the tracker has these attributes: `ap_mac`, `essid`, `radio`, `radio_proto`, `vlan`, `signal`, `rssi`, `authorized`, `is_11r`, `is_guest`, `_is_guest_by_uap`, `qos_policy_applied`, `name`, `oui`, `mac`, `ip`, `host_name` and `guest`. While it is away only `mac`, `name`, `oui` and `guest` remain.
- Entities on each enabled client's device (placeholders for now, the room-finding code is not in yet): a *Room* sensor (always unknown, with `basis` and `confidence` attributes), an *AP distance* sensor (always 0, with a `confidence` attribute) and a *Signal correction* number in dB (default 0, a per-device adjustment).
- `signal` and `rssi` are marked as unrecorded, so they do not grow the database even when the tracker's domain is recorded.

Wired clients are not tracked, and the integration does not create trackers for network devices, switches or ports, and does not control anything on the controller other than reconnecting a client.

## Per-person configuration

Room-finding needs a few facts about each person. They are read from a `unifi_room_presence:` block in your configuration (a package file works), keyed by the person entity:

```yaml
unifi_room_presence:
  people:
    person.alice:
      bedroom: master bedroom
      almost_never: [basement, garage]
      night_avoid: [foyer]
```

Plain text is fine for room names, no quotes needed. After editing, run the action `unifi_room_presence.reload` to re-read the block without a restart. A person without a block gets no bedroom and empty lists.

### Rooms (optional)

Options for each room. A room name is free text, compared without regard to case. Every option is optional, and most are read but not used yet; the *Room* sensor currently uses `occupancy_sensor` and `must_be_on` (for radio rules).

```yaml
unifi_room_presence:
  rooms:
    basement:
      occupancy_sensor: binary_sensor.basement_occupancy
      must_be_on: true
      loiter: true
      gated_by: [stairs]
      hints:
        - {entity: binary_sensor.basement_occupancy, state: "on"}
    master bathroom:
      occupancy_sensor: binary_sensor.master_bathroom_occupancy
      single_occupancy: true
      gated_by: [master bedroom]
      ap_priority:
        primary: [master bedroom]
        secondary: [back room, hallway]
    dining room:
      special_purpose:
        active_when: binary_sensor.holiday
        gathers_in: great room
    stairs:                      # a room with only a sensor: a gate, nobody is placed here
      occupancy_sensor: binary_sensor.stairs_occupancy
```

- `occupancy_sensor`: the entity that says the room is occupied.
- `must_be_on` (default false): the room is only a candidate while its occupancy sensor is on.
- `loiter`, `single_occupancy`: flags (default false).
- `ap_priority`: AP areas that count as nearer to a single occupancy room.
- `gated_by`: rooms whose sensor must be on to enter or leave the room. An entry is a room name, or `{room, margin, trap_after}` to override the global values for that gate.
- `special_purpose`: the room only counts while `active_when` is on.
- `hints`: `{entity, state}` pairs that are hard evidence for the room. An unquoted `on` is accepted.

### Settings (optional)

```yaml
unifi_room_presence:
  settings:
    night: {from: "21:00:00", to: "05:00:00"}
    gate_margin: 5
    gate_trap_after: 600
    loiter_hold: 60
```

Seconds, except `night`. The values shown are the defaults.

### Radio rules (optional)

A connection on a given band can place someone in a room of your choosing, for example 2.4 GHz meaning outside. Each of `on_2_4ghz`, `on_5ghz` and `on_6ghz` is optional, and a band without a block is skipped.

```yaml
unifi_room_presence:
  radio:
    on_2_4ghz:
      default: outside
      overrides:
        - kitchen: back yard
          must_be_on: false
        - dining room: front porch
```

- `default` is used for any other access point on that band. It can be any text, it does not have to be an area.
- Each override reads "access point area: room". The AP is matched by the area you assigned to its device. Both names must be Areas that exist, or the entry is ignored (a warning is logged when the configuration loads).
- `must_be_on` on an override is optional. Left out, it uses the room's own `must_be_on` from `rooms:`; `true` always requires the room's occupancy sensor to be on, and `false` ignores the sensor for this entry. When the sensor is required and off, the band's `default` applies.

### Access points (optional)

For each access point, keyed by the area of its device, the signal strength narrows down which rooms the client can be in, and fallbacks name rooms to add back when nothing is left.

```yaml
unifi_room_presence:
  access_points:
    hallway:
      signal_bands:
        - {min: -44, rooms: [hallway, bathroom, master bedroom]}
        - {min: -60, rooms: [front foyer, front porch]}
        - {rooms: [front porch, basement]}
      fallbacks: [master bedroom, east bedroom]
```

- Bands are checked strongest to weakest; the first whose `min` (dBm) the signal reaches is used. An entry without `min` catches everything weaker.
- Room order is kept, and room names are free text. A missing signal counts as the strongest band.
- `fallbacks` are read but not used yet.
- Until the remaining steps are built, the *Room* sensor takes the first room of the band (basis `order`, confidence 35) and lists them all in `debug_candidates`.

### Sightings (Face ID and similar)

The action `unifi_room_presence.report_sighting` records that a person was seen in a room, for example from a camera automation:

```yaml
action: unifi_room_presence.report_sighting
data:
  person: person.alice
  room: front porch
  hold: 60
```

The sighting overrides every other source for that person, including a phone that is not home, until the hold (seconds, default 60) runs out. If several overlap, the newest wins, and an older one that is still fresh takes over again when the newer one ends. Sightings are kept in memory only.

The *Room* sensor on a client's device currently reports, in this order: a fresh sighting, the radio rule, the signal bands, then the area of the access point the client is connected to. It shows the linked person's configuration in `debug_` attributes while this is being built.

## Installation

### HACS

1. In HACS, open the menu, choose *Custom repositories* and add `https://github.com/wmandra/unifi_room_presence` as an *Integration*.
2. Install *UniFi Room Presence* and restart Home Assistant.

### Manual

Copy `custom_components/unifi_room_presence` into the `custom_components` folder of your Home Assistant configuration and restart.

## Setup

*Settings > Devices & services > Add integration > UniFi Room Presence.*

- **Host, port, username, password**: a local account on the controller. Reconnecting a client needs a role that is allowed to do that; a read-only account will work for everything else.
- **Verify the SSL certificate**: off by default because controllers usually have a self-signed certificate.
- If the controller has more than one site you are asked to pick one.

## Options

*Settings > Devices & services > UniFi Room Presence > Configure.*

- **SSIDs to track**: only wireless clients on these SSIDs are tracked. Leave empty to track every SSID.
- **Detection time** (default 120 s): seconds without activity before a client counts as away.
- **Enable new trackers** (default off): newly discovered trackers are created disabled. Turn this on to have them start enabled.
- **Track guest devices** (default on): create trackers for clients the controller flags as guests, and the guest summary entities.
- **Follow Guest Status** (default off): see below.
- **Guest expiry** (default 14 days): a guest tracker that has not been seen for this long is removed, together with its device when nothing else uses it.

## Guests

A client is *flagged* as a guest when the controller sets either `is_guest` or `_is_guest_by_uap`. The `guest` attribute of each tracker follows these rules:

- A tracker that is **not linked to a person** is a guest.
- A tracker that **is linked to a person** is not a guest, unless **Follow Guest Status** is on and the client is flagged. With the option on, the controller's guest status wins even for a linked tracker, which is useful when a person is added to Home Assistant for certain guests.

A tracker counts as linked when its entity is listed in a person's `device_trackers`.

Because new trackers start disabled, a new guest device is tracked only once you enable it or turn on *Enable new trackers*.

## Action

`unifi_room_presence.reconnect_client` asks the controller to disconnect a client so that it reconnects. It targets tracker entities of this integration:

```yaml
action: unifi_room_presence.reconnect_client
target:
  entity_id: device_tracker.alice_phone
```

## Using it next to the core UniFi integration

The two can run side by side while you compare them. Home Assistant does not merge devices from different integrations. A client or access point that both integrations know about appears as two devices that share a MAC address, shown under "Linked devices" on each device page, and nothing carries over between them: assign areas to the access point devices created by this integration yourself. The new trackers get suffixed entity IDs while the old ones exist. When you are happy, link people to the new trackers (or rename them to the IDs you use today) and remove the core integration.

## Development

```
pip install -r requirements_test.txt
python -m pytest
```

The tests cover the guest and timing rules directly and import every module against stand-ins for Home Assistant and aiounifi. They do not replace a run inside Home Assistant.

## License

[MIT](LICENSE)

---

UniFi is a trademark of Ubiquiti Inc. This project is not affiliated with, endorsed by or sponsored by Ubiquiti Inc.

Developed with the assistance of Claude.ai.
