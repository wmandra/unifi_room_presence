# UniFi Room Presence

A Home Assistant integration that connects to a UniFi Network controller and gives Home Assistant what it needs to work out which room a person is in: a device tracker for every wireless client with the access point, signal strength and band it is using, a device for every access point so each one can be assigned to an area, and a QR code for joining a WLAN.

It talks to the controller directly through [aiounifi](https://github.com/Kane610/aiounifi) and is meant to replace the core UniFi Network integration for people who use it mostly for device trackers.

> **Status:** in daily use on a live UniFi Network controller. It is written against aiounifi 96 and Home Assistant 2026.10 (the requirement is `aiounifi>=96`, so a newer aiounifi that Home Assistant already has installed is kept; only 96 has been tested so far); support for Home Assistant 2026.12 is still to come. The automated tests run against stand-ins for Home Assistant, so please report anything that does not behave.

## Why

The core integration's device trackers expose few attributes, and no new ones are being added. Room-level presence needs the access point a client is attached to and its signal strength. This integration provides them as attributes of the tracker, and keeps the frequently changing ones (signal and RSSI) out of the recorder history.

## What it creates

**Controller device** (one per site)
- A *Controller connection* diagnostic binary sensor.
- *Guests present* (binary sensor) and *Guest devices* (sensor: the number of guest devices at home, with their names as an attribute; *Guests present* carries the same names as `devices`). Only when guest tracking is on.
- *Unknown location* (diagnostic sensor, **disabled by default**): the number of people who are home but have no room, with `people` and `names`.

**Access point devices** (one per access point)
- Named after the access point, with its MAC address as a connection, model and firmware. Assign each one to an area in Home Assistant. A *Clients* sensor (the clients the controller reports on the access point, with `people`, `names` and `guests` for the ones that are people or guest devices of this integration) and a *Status* diagnostic binary sensor (on while the controller reports the access point connected and adopted; attributes `adopted` and `state`, the controller's state code). Two calibration numbers for the distance estimate: *Reference signal at 1 m* (dBm, default -40) and *Path loss exponent* (default 3.0). An access point the controller no longer lists (forgotten or replaced) shows as unavailable, and its device can be deleted by hand.

**WLAN devices** (one per guest WLAN or WLAN in the SSID filter)
- A *QR code* image entity that guests can scan to join. Only WLANs the controller marks as guest networks, or whose name is in the SSID filter, get one, and only while the WLAN is enabled in the controller (a disabled WLAN gets no device). Devices of other WLANs are removed when the integration loads (unless one of their entities is enabled), and can be deleted by hand.
- A *Clients* sensor: how many wireless clients the controller reports on the WLAN's SSID right now. Clients are counted by SSID name, so two enabled WLANs with the same name show the same number.

**Client devices and trackers** (one per wireless client)
- A `device_tracker` entity per client, **disabled by default**. Enable the ones you want in the entity settings and link them to a person. The client's device is created when the tracker is enabled. It is named after the client's alias in the controller, or, with no alias, after its host name plus the last four characters of its MAC address (for example `iPhone 3ff0`), so clients that share a host name can be told apart. Home or not home follows the controller, with a configurable detection time. The device of a client whose tracker is not enabled can be deleted by hand; the controller brings the client back as a new, disabled tracker. If a tracker's entities were left "disabled by device" while the device is enabled (it can happen after disabling and re-enabling a client device), they are enabled again when the integration loads.
- While the client is connected the tracker has these attributes: `ap_mac`, `essid`, `radio`, `radio_proto`, `vlan`, `signal`, `rssi`, `authorized`, `is_11r`, `is_guest`, `_is_guest_by_uap`, `qos_policy_applied`, `signal_changed`, `ap_changed` and `radio_changed` (when each last differed, see Throttle), `powersave_enabled` (whether the access point sees the client in power save; only present when the controller reports it, and set by most idle phones, so it is not the same as iOS Low Power Mode), `name`, `oui`, `mac`, `ip`, `host_name`, `guest`, `six_ghz_capable` (true once an update has shown the client on 6 GHz, until Home Assistant restarts) and `staleness` (see Staleness). While it is away only `mac`, `name`, `oui`, `guest` and `six_ghz_capable` remain.
- Entities on each enabled client's device: a *Room* sensor (see below, with `basis` and `confidence` attributes), an *AP distance* sensor and a *Signal correction* number in dB (default 0, a per-device adjustment).
- A device for each room in your `rooms:` configuration that is also a Home Assistant Area, assigned to that area, with a *People* sensor (see below).
- On each access point's device: *Reference signal at 1 m* and *Path loss exponent* numbers, the calibration of the distance estimate.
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

Plain text is fine for room names, no quotes needed. After editing, run the action `unifi_room_presence.reload` to re-read the block without a restart. Reloading the integration from the UI does the same and also forgets the sightings, so it behaves like a start of Home Assistant. A person without a block gets no bedroom and empty lists.

### Rooms (optional)

Options for each room. A room name is free text, compared without regard to case. Every option is optional.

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
        gathers_from: [hallway, front foyer]
    stairs:                      # a room with only a sensor: a gate, nobody is placed here
      occupancy_sensor: binary_sensor.stairs_occupancy
```

- `occupancy_sensor`: the entity that says the room is occupied.
- `must_be_on` (default false): the room is only a candidate while its occupancy sensor is on.
- `loiter`, `single_occupancy`: flags (default false).
- `ap_priority`: AP areas that count as nearer to a single occupancy room.
- `gated_by`: rooms whose sensor must be on to enter or leave the room. An entry is a room name, or `{room, margin, trap_after}` to override the global values for that gate.
- `special_purpose`: the room only counts while `active_when` is on. While it is on and nothing else is left, `gathers_in` names the room to place the person in when the candidates include this room or one of `gathers_from`.
- `hints`: `{entity, state}` pairs that are hard evidence for the room. An unquoted `on` is accepted.
- `sightings`: per-room `threshold` and `hold` for a source defined in the top-level `sightings` block (see Sightings). The source must list this room.
- `activity_attribute`: the name of an attribute on the room's `occupancy_sensor` that says what is going on in the room, for example `current_activity` on a template binary sensor. The room's device then gets an *Activity* sensor with that attribute's value as text (`Watching TV`, `Cooking`). It is unknown while the sensor or the attribute is missing or empty. Without this option the room has no Activity sensor; with it but without an `occupancy_sensor` the option is ignored with a warning. The value is whatever the sensor says: the integration does not interpret it.

### Settings (optional)

```yaml
unifi_room_presence:
  settings:
    night: {from: "21:00:00", to: "05:00:00"}
    gate_margin: 5
    gate_trap_after: 600
    loiter_hold: 60
    stale_update_after: 90
    stale_signal_after: 300
    stale_ap_after: 0
    stale_night_factor: 4
    max_stale_signal: 0
    throttle_steps:
      - {after: 60, every: 30}
      - {after: 300, every: 120}
      - {after: 900, every: 600}
    throttle_max: 300
    throttle_power_save_factor: 2
    throttle_signal_delta: 3
    log_manual_sightings: false
    guests_hold_rooms: true
    hold_own_bedroom: false
    min_confidence: 0
    schema_version: 1
```

Seconds, except `night`, `stale_night_factor`, `min_confidence` and `schema_version`. The values shown are the defaults. `night` is when `night_avoid` applies and when a person's own bedroom is the last guess; `gate_margin`, `gate_trap_after` and `loiter_hold` are explained under the Room sensor, the `stale_*` ones and `max_stale_signal` under Staleness.

`log_manual_sightings` (default `false`): when `true`, every new `manual` sighting writes one line to the log (info level, logger `custom_components.unifi_room_presence.sensor`), once per tracker of the person. It says where the person really is, next to what the room finder alone answered without that sighting (room, basis, confidence, candidates, whether they agree) and what it saw (AP, signal, radio, staleness). Use it to tune the signal bands: report a `manual` sighting each time the placement is wrong, then read the lines. Turn on the logger with `logger: logs: custom_components.unifi_room_presence.sensor: info` if your log level hides info lines.

`guests_hold_rooms` (default `true`): guest devices count as occupants of a `single_occupancy` room, like people. A guest device that is placed in the room can hold it against a person, and a person can hold it against a guest; two guests compete. The rules are the same for everyone (`ap_priority`, then who is already inside, then the weaker signal, 6 GHz, the later change, and last the name; for a guest the name is its tracker's entity id). Someone already inside is displaced only by a client with a better `ap_priority`. With `false` only people count: a person always wins the room against a guest device, a guest never holds it, and two guests can share it.

`hold_own_bedroom` (default `false`): a person whose access point, radio and signal have not moved since the finder last ran for them keeps their own bedroom (`bedroom`, 72) while it is still in the pool, if the bedroom is a gated room (`gated_by`). Without it the first room with evidence (a sensor that is on) takes them at step 9: when someone else walks through the hallway that gates the bedroom, its sensor turns on and pulls a sleeper out of a bedroom whose own sensor only follows the lights, until their signal moves or the hallway is clear. The cost: someone who really walks out of the bedroom into the hallway, with a phone whose signal does not change, stays in the bedroom until the signal, the access point or the radio changes. It never brings back a room whose `must_be_on` sensor is off, and never overrides a gate, single occupancy or a sighting.

`min_confidence` (0 to 100, default 0, which changes nothing) is the lowest confidence the room finder may answer with. A result below it names no room: the Room sensor is unknown, as for `no_match`, and its `basis`, `confidence` and `candidates` attributes still show what the finder found. It applies to the finder's own steps (not to a sighting or a radio rule). A value outside 0 to 100 is ignored with a warning.

`schema_version` is the version of this YAML format, 1 today. Leave it out and it is read as 1. A configuration needs it only after a breaking change to the format: the integration then reads an older file as the version it names, logs a warning, and migrates it. A version newer than the integration reads, or one that is not a whole number of 1 or more, stops the configuration from loading with an error. New optional keys never raise the version.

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
    on_6ghz:
      overrides:
        - master bedroom: master bedroom
          min_signal: -65
```

- `default` is used for any other access point on that band. It can be any text, it does not have to be an area.
- Each override reads "access point area: room". The AP is matched by the area you assigned to its device. Both names must be Areas that exist, or the entry is ignored (a warning is logged when the configuration loads).
- `must_be_on` on an override is optional. Left out, it uses the room's own `must_be_on` from `rooms:`; `true` always requires the room's occupancy sensor to be on, and `false` ignores the sensor for this entry. When the sensor is required and off, the band's `default` applies.
- `min_signal` on an override is optional: the entry applies only while the client's signal is at least that strong (`-65` means -65 dBm or stronger). With a weaker signal, or none, the entry is skipped and the next entry, then the band's `default`, is tried; if none gives a room the signal bands decide. Use it so a weak 6 GHz link through an open door does not put a phone in the access point's room.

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
- A band with `rooms: []` is an empty band: no room is possible at those signals, so the answer is unknown (`no_match`, confidence 0) and nothing else is guessed. For example `- {min: -70, rooms: [kitchen]}` followed by `- {rooms: []}` makes everything weaker than -70 dBm unknown. It is different from a signal that no band reaches: that goes on to the fallbacks and the later steps. `rooms` must be written as an empty list; a missing or blank `rooms` is ignored with a warning. On a band with `radio` it applies to that radio only, so `- {radio: 6ghz, min: -60, rooms: []}` makes a 6 GHz client unknown between the stronger bands and -60 dBm while other radios use the plain bands. An empty band ends the placement at once, so its `penalty` has no effect; to guess with less trust, list rooms and give the band a `penalty` instead.
- Room order is kept, and room names are free text. A missing signal counts as the strongest band.
- `fallbacks` are added back when nothing else is left (step 5 below).
- `radio` on a band (`2_4ghz`, `5ghz` or `6ghz`) makes it apply to clients on that radio only; a band without `radio` applies to every radio. A client is checked against its radio's bands and the bands without `radio` together, strongest `min` first, and at an equal `min` the band of its radio goes first. So a radio band is only tried before a plain band when its `min` is stronger, and a client weaker than all of its radio's bands falls through to the plain bands, including the plain catch-all. An entry without `min` catches everything weaker, the radio's own before the plain one. The edge flag compares a signal with the neighbouring bands in that combined list. This gives each radio its own floors, since 6 GHz usually reads weaker than 5 GHz at the same spot.
- `penalty` on a band takes that many points off the confidence of a placement made from it (the same kind of penalty as the band edge, never below 5). It does not change which room is chosen, and it applies to every basis, a `sensor` or `claim` placement included. With `min_confidence` set, a placement whose confidence ends up below it becomes an unknown room, so a penalty turns a weak band into Unknown.
- `must_be_on` on a band is optional. Left out, each room in the band uses its own `must_be_on` from `rooms:`. `false` skips the test for the rooms of that band (a room is a candidate whatever its occupancy sensor says), `true` forces it. It is the same key and meaning as on a `radio` override, and it only reaches the rooms the band names, not rooms added from fallbacks or sightings. Everything after the pruning step still applies: gates, single occupancy, habits. A bypassed room has no sensor evidence, so it counts as one of the band's rooms in the usual order (`single` or `pruned` when it is the only one) and is not a `hints` win; add a `penalty` to the band to lower the confidence of such a placement. Example for a room with a motion sensor that goes quiet while someone sits still: `- {min: -49, rooms: [living room], must_be_on: false}` followed by weaker bands that still need the sensor. The room's Occupied sensor counts a person placed in it, whatever its occupancy sensor says.

```yaml
unifi_room_presence:
  access_points:
    master bedroom:
      signal_bands:
        - {radio: 6ghz, min: -45, rooms: [master bedroom]}
        - {min: -60, rooms: [master bedroom, bathroom]}
        - {rooms: [hallway, bathroom]}
```

### The Room sensor

For a connected client the Room sensor decides in this order, and the first step that settles it gives the `basis` and its `confidence`:

1. **sighting** (its own `basis`, confidence 99 by default, 100 for `manual`): the best fresh `report_sighting` for the person at or above its threshold, even if their phone is away. Weaker sightings are kept as hints (see below).
2. **not connected**: no room.
3. **radio rule** (`radio`, 90), if configured.
4. **access point and signal**: the rooms of the signal band are narrowed down:
   - Rooms with `must_be_on` stay only while their occupancy sensor is on (a band's own `must_be_on` overrides this for its rooms).
   - A gated room can only be entered or left while one of its gate rooms has its sensor on, or for `gate_margin` seconds after it turned off. The gates are skipped while the client has no room yet. A person in a closed gated room is held there, until `gate_trap_after` seconds have passed (the shortest of the room's gates) with no gate open, and either the evidence no longer includes the room, or it is a room they almost never use (`almost_never`, plus `night_avoid` at night) and the evidence has a room they do not avoid. The gates are then skipped, as for a client with no room. The check is repeated every time, and the time in a room restarts only when the room changes.
   - A single occupancy room that someone else holds is removed, even when it is the only room left (a person held in it by a closed gate included; they carry on to the fallbacks). When two people compete, the one on the access point listed in `ap_priority` wins, then the one already inside, then (on the same access point) the one with the weaker signal. If that is still equal, a client that has been seen on 6 GHz and is not on 6 GHz now wins (the tracker's `six_ghz_capable` attribute is set by the first update that shows it on 6 GHz and lasts until Home Assistant restarts), then the one whose signal or access point changed most recently (the likelier one to have just moved in; a phone that keeps reporting the same values has not moved), and last the person's name, so the answer is always the same. Fallbacks skip such a room too.
   - One room left: `sensor` (92, a `must_be_on` room), `gate` (70), `pruned` or `single` (85), or `claim` (92, a single occupancy room).
5. **sighting hints and fallbacks**: with several rooms left, the rooms of the person's weaker sightings narrow the pool, if any of them is in it (one room left: `hints`, 80). When nothing is left, the sightings' rooms and then the access point's `fallbacks` fill the pool (one room left: `fallback`, 50).
6. **special purpose** (`context`, 79): a room with `special_purpose` is dropped unless its entity is on. While it is on and nothing else is left, `gathers_in` places the person there (when the candidates include the room or one named in `gathers_from`).
7. **loiter**, when nothing is left: a loiter room the client was in less than `loiter_hold` seconds ago is kept (`loiter`, 55); otherwise `no_match`, 0, and the room is unknown.
8. **habits** (`habit`, 75): rooms in the person's `almost_never` (and `night_avoid` at night) are dropped, never the last room.
   - With `hold_own_bedroom`: a person who has not moved keeps their own gated bedroom if it is still in the pool (`bedroom`, 72).
9. **hints** (`hints`, 80): the first room that has `must_be_on` or a matching hint.
10. The rooms are ranked: the person's own bedroom, then the others, then other people's bedrooms. The first one whose occupancy sensor is on wins (`occupied`, 60), never another person's bedroom. At night the own bedroom is the last guess (`night`, 65).
11. **order** (35): the first ranked room.

The confidence is reduced by 25 without a signal, 10 within 3 dB of a band edge (not for `sensor` and `claim`), 20, 10 or 5 when the client's data is `stale update`, `stale signal` or `stale ap` (see Staleness), and 5 when a gate was skipped for the room chosen. The answer is recalculated when a tracker, a sensor, a hint, a `special_purpose` entity or a room's *People* changes, and every 10 seconds for the steps that depend on time alone. If the AP's area has no `access_points` entry, the area itself is used.

### People in a room

Each room in `rooms:` whose name is an Area gets a device in that area with a *People* sensor. Its state is the number of people in the room, the attribute `people` lists their person entities, `names` their friendly names in the same order, and the attribute `occupancy_sensor` is the room's `occupancy_sensor` from the configuration (empty when it has none). A person is in the room that the *Room* sensor of their most confident tracker reports (the most recently updated one if equal), for every person that has one of this integration's trackers. The icon follows the count: an outline for nobody, one person for one, and several people for two or more. A connected guest device (see Guests) that has a *Room* is placed the same way: the attribute `guests` lists the entity ids of the guest devices there. `people`, `names` and the count stay people only. Room names are compared without regard to case. A room that is only a sensor, such as stairs, gets no device.

#### Staleness

The integration keeps three timestamps per client, in memory only (they start again when Home Assistant restarts or the client connects anew): when the controller last reported the client, when the signal last differed from the current one, and when the access point last differed. The tracker's `staleness` attribute (only while connected) shows the first that applies:

- `stale update`: no report for `stale_update_after` seconds (default 90).
- `stale signal`: reports keep arriving but the signal has not changed for `stale_signal_after` seconds (default 300).
- `stale ap`: the access point has not changed for `stale_ap_after` seconds (default 0, off; a person sitting still never changes access point).
- `ok` otherwise.

A setting of 0 turns that check off. At night all three limits are multiplied by `stale_night_factor` (default 4), since people are still then. The room finder lowers the confidence by 20, 10 or 5 for the three states. `max_stale_signal` (default 0, off) is stricter: when the signal has not changed for that many seconds, outside the night hours, the Room sensor stops trusting it: no room, `basis` `stale`, confidence 0, and the next evaluation starts as for a client with no room. Sightings, away and radio rules are still answered before it.

#### Throttle

A client whose access point, radio and signal have not changed is told the same thing again and again, and every other person's walk (a room sensor, a gate, a People sensor) would run the room finder for it with a different pool. So the finder runs for it less often the older that is, and keeps its room in between.

- **Runs at once:** a change of access point or radio, a signal that moved by `throttle_signal_delta` dB or more since it last moved (default 3; a smaller wobble does not count, a slow drift adds up), a sighting, a change of configuration, the first run, and any client that has no room.
- **Throttled:** everything else: a room sensor, a People sensor, a report with the same values, the 10 second timer. Below the first step (60 s) every trigger still runs the finder. `throttle_steps` lists `{after, every}` in seconds: once the signal has not moved for `after` seconds, the finder runs at most every `every` seconds (the last step reached counts). `stale_night_factor` stretches the steps at night and `throttle_power_save_factor` (default 2) while the access point sees the client in power save; they multiply, and `throttle_max` (default 300, 0 for no cap) limits the result. `throttle_steps: []` turns the throttle off.
- **A run that is put off** is not lost: one timer runs the finder when the interval is up.
- **Lost evidence** is checked on every trigger, throttled or not: if the room the client is in is `must_be_on` and its sensor is off, or a single occupancy room that someone else now holds, the finder runs at once. With the signal stale too (`stale update` or `stale signal`) the client is unknown (`basis` `stale`) instead of being placed again on an old signal.

The tracker's `signal_changed`, `ap_changed` and `radio_changed` attributes are the times (UTC) these last differed.

More entities sit on each room device. *Entered or left* is an `event` entity with the types `person_entered` and `person_left` and the event data `person` and `name`; nothing fires for who is already there when it starts or while Home Assistant starts. *Last occupied* is a timestamp sensor holding when the room last went from clear to occupied (the same reading as *Occupied*); it keeps its value across restarts and is unknown until the first time. *Status* is a diagnostic sensor, **disabled by default**, reading `configured` when the room has any option in `rooms:` and `defaults` otherwise, with the attributes `must_be_on`, `loiter`, `single_occupancy`, `gated_by` (the names of its gate rooms), `occupancy_sensor` and `activity_attribute`. *Activity* (only for rooms with `activity_attribute` in `rooms:`) is a sensor with the value of that attribute of the room's occupancy sensor, unknown while it is missing or empty, with the attributes `occupancy_sensor` and `attribute`.

Next to it each room device has an *Occupied* binary sensor (device class `occupancy`). It is on when anyone or a guest device is placed in the room, or when the room's `occupancy_sensor` is on, and carries the same `people`, `names`, `guests` and `occupancy_sensor` attributes, except that `names` ends with `Guest` when one guest device is placed (`Guests` for more than one), and reads `Clear` when nobody and no guest is placed and the room's sensor is off, and `Unknown` when nobody and no guest is placed but the room's sensor is on. Being a binary sensor, it gets the on/off icon colours in dashboards, including for attribute rows such as `names`. Point the room's `occupancy_sensor` at a different entity than this one: if it names the room's own Occupied sensor the integration logs an error once and ignores it, since the sensor would otherwise hold itself on.

### AP distance

The *AP distance* sensor estimates the distance in metres from the access point a client is on: `10 ** ((a - signal) / (10 * n))`, where `a` is the access point's *Reference signal at 1 m* (default -40 dBm) plus the device's *Signal correction*, plus 7 dB on 2.4 GHz, and `n` is the access point's *Path loss exponent* (default 3). The result is kept between 0.9 and 30 m. The attribute `confidence` is `low` on 2.4 GHz, below -67 dBm, or when the estimate went past 30 m, and `ok` otherwise. The sensor is unknown while the client is not connected.

### Sightings (Face ID, a door tag, a manual fix)

The action `unifi_room_presence.report_sighting` records that a person was seen in a room, for example from a camera automation:

```yaml
action: unifi_room_presence.report_sighting
data:
  person: person.alice
  room: front porch
  basis: face          # optional, what saw them
  confidence: 87       # optional, 1 to 100
  hold: 60             # optional, seconds
```

`person` and `room` are required. `person` must be listed under `people` and `room` under `rooms` in the `unifi_room_presence` configuration (an empty entry is enough), or the action fails. A confidence of 0 or below is silently ignored; above 99 it counts as 99. Without a `confidence` it is 99, without a `basis` it is `sighting`, and without a `hold` the hold of the basis applies (60 seconds by default). The `basis` is what the *Room* sensor reports, so any name works (a camera, a lock, a tag) without configuring anything: an unconfigured basis is a sighting with a threshold of 50 that holds for 60 seconds in any room. `manual` is built in and always has confidence 100, so it beats every other sighting; use it to place someone by hand.

Every accepted call is kept in memory, per person, until its hold runs out. The room finder then uses them like this:

- Step 0: the sighting with the highest confidence that is at or above its threshold decides the room (the newest wins a tie), even if the phone is away. If none qualifies, the finder carries on.
- Hints: a sighting below its threshold, or from a `hint` source, adds its room as a candidate. After the signal bands, `must_be_on` and the gates, if several rooms are left and a sighting's room is one of them, the finder keeps only those; if no room is left, the sightings' rooms come before the access point's `fallbacks`.

To change a threshold, a hold, or what counts as a hint, define the source in the `sightings:` block:

```yaml
unifi_room_presence:
  sightings:
    - name: face            # the basis; lowercase letters, digits and underscores
      type: sighting        # sighting (default) or hint
      threshold: 60         # 1 to 99, default 1
      hold: 120             # seconds, default 60
      rooms: [front porch, foyer]
    - name: garage_cam
      type: hint            # never decides a room by itself
      threshold: 70
      rooms: [garage]
  rooms:
    foyer:
      sightings:
        face: {threshold: 40, hold: 30}   # this room only; type cannot change
```

- With `type: sighting`, a score at or above the threshold decides step 0; a lower one is kept as a hint. With `type: hint`, a score at or above the threshold is a hint and a lower one is ignored.
- A configured source only works in its `rooms`; a call for another room fails.
- `name` cannot be one of the room finder's own bases (`sensor`, `gate`, `pruned`, `single`, `claim`, `bedroom`, `fallback`, `context`, `loiter`, `no_match`, `habit`, `hints`, `occupied`, `night`, `order`, `radio`, `stale`) or `sighting` or `manual`. A wrong `sightings` block fails the load, with a message in the log.

Sightings are kept in memory only.

The *Room* sensor on a client's device currently reports, in this order: a fresh sighting, the radio rule, the signal bands, then the area of the access point the client is connected to.

## Dashboard cards

Two dashboard cards are made for this integration. Both are installed separately (HACS custom repositories) and follow its sensors:

- [Room Presence Card](https://github.com/wmandra/lovelace-room-presence-card): who is in each room, as a list or a grid with the area pictures. With no configuration it lists every room's *People* sensor, taking the name and picture from the room's area, the people from the `people` attribute and the occupancy sensor from the `occupancy_sensor` attribute.
- [Person Presence Card](https://github.com/wmandra/lovelace-person-presence-card): where each person is, from the *Room* sensor of their phone, with the `confidence` and `basis` attributes shown under the room (built-in short labels for every basis).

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
- **SSIDs to auto-enable**: new trackers of clients on these SSIDs (pick the guest SSID here) start enabled, whatever *Enable new trackers* says. It applies when a tracker is created: a tracker you disabled by hand stays disabled, and trackers that already exist are not touched (use the `enable_tracker` action). Guest trackers on them are removed by *Guest expiry* like any other guest.
- **Detection time** (default 120 s): seconds without activity before a client counts as away.
- **Enable new trackers** (default off): newly discovered trackers are created disabled. Turn this on to have them start enabled.
- **Track guest devices** (default on): create trackers for clients the controller flags as guests, and the guest summary entities.
- **Follow Guest Status** (default off): see below.
- **Guest expiry** (default 14 days): a guest tracker that has not been seen for this long is removed, together with its device when nothing else uses it.

**Repairs.** When two enabled trackers have the same name (the UniFi alias, or the host name with the end of the MAC when there is no alias), a warning appears under *Settings > System > Repairs* naming both MACs. Give each client its own alias in UniFi, or disable one tracker. It clears by itself when the names differ. Clients that only share a host name, such as two iPhones, are not flagged, because the end of the MAC already tells them apart.

## Guests

A client is *flagged* as a guest when the controller sets either `is_guest` or `_is_guest_by_uap`. The `guest` attribute of each tracker follows these rules:

- A tracker that is **not linked to a person** is a guest.
- A tracker that **is linked to a person** is not a guest, unless **Follow Guest Status** is on and the client is flagged. With the option on, the controller's guest status wins even for a linked tracker, which is useful when a person is added to Home Assistant for certain guests.

A tracker counts as linked when its entity is listed in a person's `device_trackers`.

Because new trackers start disabled, a new guest device is tracked only once you enable it or turn on *Enable new trackers*.

The integration logs a warning, once per problem, when a tracker is listed on two people, or when an enabled tracker is on nobody and the controller does not flag it as a guest (so it counts as a guest). Both usually mean a person was linked to the wrong device.

## Action

`unifi_room_presence.reconnect_client` asks the controller to disconnect a client so that it reconnects. It targets tracker entities of this integration:

```yaml
action: unifi_room_presence.reconnect_client
target:
  entity_id: device_tracker.alice_phone
```

`unifi_room_presence.enable_tracker` turns on a client's tracker by its MAC address, as the entity settings do, so you do not have to find the right tracker in the entity list for a MAC you took from the controller's client list. Turning one off is done in the entity settings. `mac` is one address or a list, in any usual spelling (`AA:BB:CC:DD:EE:FF`, `aa-bb-cc-dd-ee-ff`, `aabbccddeeff`):

```yaml
action: unifi_room_presence.enable_tracker
data:
  mac: ["aa:bb:cc:dd:ee:ff", "11-22-33-44-55-66"]
```

The tracker has to exist already: it is registered, disabled, when the client connects and passes the integration's SSID and guest filters (new trackers start disabled unless *Enable new trackers* is on). A MAC with no tracker, or text that is not a MAC, fails the call before anything is changed. Enabling reloads the integration a moment later, so the tracker and the entities of its device (Room, AP distance and so on) are created, like turning on the entity in the settings. A tracker that is already enabled is left alone.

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
