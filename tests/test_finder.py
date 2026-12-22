"""Unit tests for the room finder, one step at a time."""

from __future__ import annotations

import sys
from pathlib import Path

from dataclasses import replace

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import stubs  # noqa: E402

stubs.install()

from custom_components.unifi_room_presence import finder  # noqa: E402
from custom_components.unifi_room_presence.access_points import parse_access_points  # noqa: E402
from custom_components.unifi_room_presence.people import PersonConfig  # noqa: E402
from custom_components.unifi_room_presence.rooms import parse_rooms  # noqa: E402
from custom_components.unifi_room_presence.settings import parse_settings  # noqa: E402

HOUSE = yaml.safe_load("""
settings: {gate_margin: 5, gate_trap_after: 600, loiter_hold: 60}
rooms:
  hallway: {occupancy_sensor: binary_sensor.hall, must_be_on: true, loiter: true}
  kitchen: {occupancy_sensor: binary_sensor.kitchen, loiter: true}
  bathroom:
    occupancy_sensor: binary_sensor.bath
    must_be_on: true
    single_occupancy: true
    ap_priority: {primary: [hallway], secondary: [kitchen]}
  wc1: {single_occupancy: true}
  wc2: {single_occupancy: true}
  master bedroom:
    gated_by: [hallway]
    hints: [{entity: media_player.tv, state: playing}]
  den: {}
  en suite:
    occupancy_sensor: binary_sensor.suite
    must_be_on: true
    single_occupancy: true
    gated_by: [master bedroom]
    ap_priority: {primary: [zed]}
  guest bedroom: {gated_by: [hallway]}
  loft: {gated_by: [{room: hallway, trap_after: 120}, {room: kitchen, trap_after: 900}]}
  stairs: {occupancy_sensor: binary_sensor.stairs}
  basement: {gated_by: [stairs], loiter: true}
  dining room:
    occupancy_sensor: binary_sensor.dining
    must_be_on: true
    special_purpose: {active_when: binary_sensor.holiday, gathers_in: great room, gathers_from: [hallway]}
access_points:
  hallway:
    signal_bands:
      - {min: -50, rooms: [hallway, bathroom, master bedroom]}
      - {rooms: [hallway, den, basement]}
    fallbacks: [master bedroom]
  kitchen:
    signal_bands:
      - {min: -60, rooms: [kitchen]}
      - {rooms: [kitchen, dining room, den]}
  hall2: {signal_bands: [{rooms: [hallway]}]}
  hall4: {signal_bands: [{rooms: [master bedroom, guest bedroom]}]}
  hall5: {signal_bands: [{rooms: [den]}], fallbacks: [loft]}
  hall6: {signal_bands: [{rooms: [en suite, den]}], fallbacks: [master bedroom]}
  hall9:
    signal_bands:
      - {min: -50, rooms: [hallway]}
      - {min: -70, rooms: [kitchen]}
      - {rooms: []}
    fallbacks: [den]
  hall7: {signal_bands: [{rooms: [en suite]}]}
  hall8: {signal_bands: [{rooms: [bathroom]}], fallbacks: [en suite]}
  zed: {signal_bands: [{rooms: [den, master bedroom]}]}
  wc: {signal_bands: [{rooms: [wc1, wc2]}]}
  closet:
    signal_bands: [{min: -50, rooms: [hallway]}]
    fallbacks: [den, hallway]
  attic: {signal_bands: [{min: -50, rooms: [den]}]}
  dining:
    signal_bands: [{rooms: [dining room]}]
  hall3: {signal_bands: [{rooms: [kitchen, dining room, den]}]}
""")
AREAS = {"hallway", "kitchen", "hall2", "hall4", "hall5", "hall6", "hall7", "hall8", "hall9", "zed", "wc", "closet", "attic", "dining", "hall3", "hall10"}


def canonical(name):
    return name.strip().lower() if name and name.strip().lower() in AREAS else None


def make(on=(), ages=None, states=None, inside=None, **kw):
    ages = ages or {}
    states = states or {}
    inside = inside or {}
    cfg = parse_rooms(HOUSE)
    return finder.Context(
        rooms=cfg,
        settings=parse_settings(HOUSE),
        access_points=parse_access_points(HOUSE),
        canonical=canonical,
        sensor_on=lambda room: room in on,
        sensor_age=lambda room: ages.get(room),
        entity_state=lambda entity: states.get(entity),
        inside=lambda room: inside.get(room, []),
        **kw,
    )


def place(ap, signal, **kw):
    return finder.place(make(**kw), ap, signal)


def test_an_ap_without_configuration_gives_none():
    assert place("attic2", -40) is None
    assert place(None, -40) is None


def test_a_single_candidate_is_single_and_a_sensor_room_is_sensor():
    r = place("kitchen", -50)
    assert (r.room, r.basis, r.confidence) == ("kitchen", "single", 85)
    r = place("hall2", -50, on={"hallway"})
    assert (r.room, r.basis, r.confidence) == ("hallway", "sensor", 92)


def test_must_be_on_prunes_and_a_closed_gate_with_no_starting_point_is_bypassed():
    r = place("hallway", -45)
    assert (r.room, r.basis) == ("master bedroom", "pruned")
    assert r.confidence == 85 - 5  # the gate was bypassed
    assert r.candidates == ("hallway", "bathroom", "master bedroom")


def test_an_open_gate_lets_the_gated_room_through_and_a_room_with_a_sensor_wins():
    r = place("hallway", -45, on={"hallway"})
    assert (r.room, r.basis, r.confidence) == ("hallway", "hints", 80)


def test_a_gate_stays_open_for_the_margin_after_its_sensor_turns_off():
    ctx_kw = dict(current_room="den", current_age=100.0)
    closed = place("hallway", -45, ages={"hallway": 6.0}, **ctx_kw)
    assert closed.basis != "pruned" or closed.room != "master bedroom"
    opened = place("hallway", -45, ages={"hallway": 2.0}, **ctx_kw)
    assert (opened.room, opened.basis) == ("master bedroom", "pruned")


def test_a_closed_gate_blocks_a_person_who_is_elsewhere_and_they_stay_put_if_they_loiter():
    r = place("hallway", -45, current_room="kitchen", current_age=30.0)
    assert (r.room, r.basis, r.confidence) == ("kitchen", "loiter", 55)
    r = place("hallway", -45, current_room="kitchen", current_age=90.0)
    assert (r.room, r.basis, r.confidence) == (None, "no_match", 0)


def test_someone_in_a_gated_room_stays_there_while_the_gate_is_closed():
    # Still there: the evidence agrees, so it is simply kept.
    r = place("hallway", -45, current_room="master bedroom", current_age=100.0)
    assert (r.room, r.basis, r.confidence) == ("master bedroom", "pruned", 85)
    # The signal weakens and no longer includes the room, but the closed gate holds them.
    r = place("hallway", -70, current_room="master bedroom", current_age=100.0)
    assert (r.room, r.basis, r.confidence) == ("master bedroom", "fallback", 50)


def test_trap_release_after_the_configured_time():
    # In the master bedroom 700 s, the evidence no longer includes it (weak signal).
    held = place("hallway", -70, current_room="master bedroom", current_age=100.0)
    assert held.room == "master bedroom"
    freed = place("hallway", -70, current_room="master bedroom", current_age=700.0)
    assert freed.room == "den" and freed.basis == "order"


def test_a_room_the_person_avoids_is_released_after_the_trap_time_when_a_better_one_is_in_the_pool():
    avoids = PersonConfig(almost_never=("guest bedroom",))
    kw = dict(current_room="guest bedroom", person_config=avoids)
    # Both rooms are in the evidence and the gate is closed: held until the timer runs out.
    held = place("hall4", -50, current_age=100.0, **kw)
    assert held.room == "guest bedroom"
    freed = place("hall4", -50, current_age=700.0, **kw)
    assert (freed.room, freed.basis) == ("master bedroom", "habit")
    # An open gate never needed releasing, and the habit rules still decide.
    opened = place("hall4", -50, current_age=700.0, on={"hallway"}, **kw)
    assert opened.room == "master bedroom"


def test_the_shortest_trap_after_of_the_rooms_gates_decides():
    # The loft has two gates, 120 s and 900 s. Held at 100 s, released at 130 s.
    held = place("hall5", -50, current_room="loft", current_age=100.0)
    assert (held.room, held.basis) == ("loft", "fallback")
    freed = place("hall5", -50, current_room="loft", current_age=130.0)
    assert (freed.room, freed.basis) == ("den", "single")
    # A room with the global value is still held at 130 s.
    other = place("hallway", -70, current_room="master bedroom", current_age=130.0)
    assert other.room == "master bedroom"


def test_an_open_gate_means_no_hold_at_all():
    # The kitchen gate is open, so the person is not held and nothing is released.
    kw = dict(current_room="loft", current_age=130.0, on={"kitchen"})
    r = place("hall5", -50, **kw)
    assert r.room == "den"


def test_night_avoid_releases_only_at_night():
    cfg = PersonConfig(night_avoid=("guest bedroom",))
    kw = dict(current_room="guest bedroom", current_age=700.0, person_config=cfg)
    assert place("hall4", -50, **kw).room == "guest bedroom"
    freed = place("hall4", -50, night=True, **kw)
    assert (freed.room, freed.basis) == ("master bedroom", "habit")


def test_the_release_is_checked_every_time_and_the_age_is_not_stored():
    # Same person, same room, same age: only the evidence differs.
    weak = place("hallway", -70, current_room="master bedroom", current_age=700.0)
    assert weak.room == "den"  # released: the evidence no longer includes the room
    strong = place("hallway", -45, current_room="master bedroom", current_age=700.0)
    assert (strong.room, strong.basis) == ("master bedroom", "pruned")  # held again


SUITE_HOLDER = finder.Occupant("person.other", "zed", -50)  # on the room's primary access point


def test_a_gate_hold_never_gives_a_second_person_a_single_occupancy_room():
    # Held in the en suite by the closed gate (the pool is cut to it), but
    # someone on its primary access point has it: not a second person.
    kw = dict(current_room="en suite", current_age=100.0, on={"en suite"})
    alone = place("hall6", -50, **kw)
    assert (alone.room, alone.basis) == ("en suite", "gate")
    held = place("hall6", -50, inside={"en suite": [SUITE_HOLDER]}, **kw)
    assert (held.room, held.basis) == ("master bedroom", "fallback")


def test_a_lone_candidate_is_not_given_to_a_second_person_either():
    kw = dict(on={"en suite"})
    alone = place("hall7", -50, **kw)
    assert (alone.room, alone.basis) == ("en suite", "sensor")
    held = place("hall7", -50, inside={"en suite": [SUITE_HOLDER]}, **kw)
    assert (held.room, held.basis) == (None, "no_match")


def test_a_fallback_skips_a_single_occupancy_room_someone_else_holds():
    kw = dict(on={"en suite"})  # the bathroom (the band) needs its sensor: empty pool
    free = place("hall8", -50, **kw)
    assert (free.room, free.basis) == ("en suite", "fallback")
    held = place("hall8", -50, inside={"en suite": [SUITE_HOLDER]}, **kw)
    assert (held.room, held.basis) == (None, "no_match")


def test_the_holder_stays_in_a_single_occupancy_room_with_a_lone_candidate():
    # The person already inside is not removed by themselves.
    me = finder.Occupant("person.me", "hall7", -50)
    r = place("hall7", -50, on={"en suite"}, person="person.me", inside={"en suite": [me]})
    assert (r.room, r.basis) == ("en suite", "sensor")


def test_an_avoided_gated_room_is_kept_when_it_is_the_only_choice_or_the_own_bedroom():
    # Nothing better in the pool: the avoided room stays.
    only = PersonConfig(almost_never=("master bedroom",))
    r = place("zed", -50, current_room="master bedroom", current_age=700.0, person_config=only)
    assert r.room in ("master bedroom", "den")
    # The person's own bedroom is not in their almost_never list, so nothing is released.
    own = PersonConfig(bedroom="guest bedroom", almost_never=("master bedroom",))
    r = place("hall4", -50, current_room="guest bedroom", current_age=700.0, person_config=own,
              bedrooms=("guest bedroom", "master bedroom"))
    assert r.room == "guest bedroom"


def test_a_room_that_is_occupied_by_someone_else_is_removed_from_a_single_occupancy_pool():
    other = finder.Occupant("person.other", "hallway", -60)
    r = place(
        "hallway", -45, on={"bathroom"}, person="person.me",
        inside={"bathroom": [other]},
    )
    assert (r.room, r.basis) == ("master bedroom", "pruned")
    # They are on a nearer AP than the secondary one: the room is kept.
    far = finder.Occupant("person.other", "kitchen", -60)
    r = place("hallway", -45, on={"bathroom"}, person="person.me", inside={"bathroom": [far]})
    assert (r.room, r.basis) == ("bathroom", "hints")


def test_a_person_already_inside_keeps_the_room_against_a_weaker_neighbour():
    me = finder.Occupant("person.me", "hallway", -45)
    other = finder.Occupant("person.zz", "hallway", -40)
    # Same AP and rank, I am inside; the other's signal is stronger, so I keep it.
    r = place("hallway", -45, on={"bathroom"}, person="person.me",
              inside={"bathroom": [me, other]})
    assert r.room == "bathroom"
    weaker = finder.Occupant("person.zz", "hallway", -50)
    r = place("hallway", -45, on={"bathroom"}, person="person.me",
              inside={"bathroom": [me, weaker]})
    assert r.room == "master bedroom"  # the macro's rule: the weaker signal blocks me


def test_claiming_the_last_single_room_unless_it_is_avoided():
    held = finder.Occupant("person.other", "wc", -50)
    r = place("wc", -50, person="person.me", inside={"wc2": [held]})
    assert (r.room, r.basis, r.confidence) == ("wc1", "claim", 92)
    avoiding = PersonConfig(almost_never=("wc1",))
    r = place("wc", -50, person="person.me", person_config=avoiding,
              inside={"wc2": [held]})
    assert (r.room, r.basis, r.confidence) == ("wc1", "order", 35)


def test_fallbacks_fill_an_empty_pool_and_skip_rooms_that_need_a_sensor():
    r = place("closet", -70)  # too weak for the only band
    assert (r.room, r.basis, r.confidence) == ("den", "fallback", 50)


def test_an_empty_band_is_unknown_and_does_not_guess():
    assert place("hall9", -45, on=("hallway",)).room == "hallway"
    assert place("hall9", -65, on=("kitchen",)).room == "kitchen"
    # Past the last real band: no room, although there are fallbacks and hints.
    for kw in ({}, {"hint_rooms": ("den",)}, {"on": ("kitchen",)}):
        r = place("hall9", -75, **kw)
        assert (r.room, r.basis, r.confidence, r.candidates) == (None, "no_match", 0, ())
    # A signal no band reaches (no empty band) still goes on to the fallbacks.
    assert place("closet", -70).basis == "fallback"


def test_sighting_hints_narrow_a_pool_of_several_rooms():
    base = place("hall3", -70)
    assert base.room != "den"
    r = place("hall3", -70, hint_rooms=("den",))
    assert (r.room, r.basis) == ("den", "hints")
    # A hint for a room that is not in the pool changes nothing.
    assert place("hall3", -70, hint_rooms=("bathroom",)) == base


def test_sighting_hints_come_before_the_aps_fallbacks_for_an_empty_pool():
    r = place("closet", -70, hint_rooms=("kitchen",))
    assert (r.room, r.basis) == ("kitchen", "order")  # kitchen and den, kitchen ranked first
    assert r.candidates == ()
    # The sighting ranking decides the order.
    assert place("closet", -70, hint_rooms=("den", "kitchen")).room == "den"


def test_a_sighting_hint_still_obeys_must_be_on_in_an_empty_pool():
    # hallway needs its sensor, which is off, so only the fallback den is left.
    r = place("closet", -70, hint_rooms=("hallway",))
    assert (r.room, r.basis) == ("den", "fallback")
    r = place("closet", -70, on={"hallway"}, hint_rooms=("hallway",))
    assert r.room == "hallway"


def test_nothing_left_is_no_match():
    r = place("attic", -70)
    assert (r.room, r.basis, r.confidence) == (None, "no_match", 0)


def test_a_special_purpose_room_is_dropped_unless_its_entity_is_on():
    r = place("hall3", -50, on={"dining room"})
    assert (r.room, r.basis) == ("kitchen", "order")
    r = place("hall3", -50, on={"dining room"}, states={"binary_sensor.holiday": "on"})
    assert (r.room, r.basis) == ("dining room", "hints")


def test_an_empty_pool_on_a_special_day_gathers_in_the_named_room():
    r = place("dining", -50, states={"binary_sensor.holiday": "on"})
    assert (r.room, r.basis, r.confidence) == ("great room", "context", 79)
    r = place("dining", -50)
    assert (r.room, r.basis) == (None, "no_match")


def test_habits_prune_avoided_rooms_but_never_the_last():
    cfg = PersonConfig(almost_never=("kitchen",))
    r = place("hall3", -50, person_config=cfg)
    assert (r.room, r.basis, r.confidence) == ("den", "habit", 75)
    everything = PersonConfig(almost_never=("kitchen", "den"))
    r = place("hall3", -50, person_config=everything)
    assert r.basis == "order"


def test_night_avoid_only_applies_at_night():
    cfg = PersonConfig(night_avoid=("kitchen",))
    assert place("hall3", -50, person_config=cfg).basis == "order"
    r = place("hall3", -50, person_config=cfg, night=True)
    assert (r.room, r.basis) == ("den", "habit")


def test_a_hint_entity_in_the_right_state_is_evidence():
    r = place("zed", -50, states={"media_player.tv": "playing"})
    assert (r.room, r.basis) == ("master bedroom", "hints")
    assert r.confidence == 80 - 5  # its gate is closed with no starting point
    r = place("zed", -50, states={"media_player.tv": "idle"})
    assert r.basis == "order" and r.room == "den"


def test_own_bedroom_is_ranked_first_and_other_peoples_last():
    cfg = PersonConfig(bedroom="master bedroom")
    r = place("zed", -50, person_config=cfg, bedrooms=("master bedroom", "den"))
    assert (r.room, r.basis) == ("master bedroom", "order")
    cfg = PersonConfig(bedroom="x")
    r = place("zed", -50, person_config=cfg, bedrooms=("den",))
    assert r.room == "master bedroom"  # den is someone else's bedroom


def test_a_room_with_its_sensor_on_beats_order_but_not_another_persons_bedroom():
    r = place("hall3", -50, on={"kitchen", "dining room"})
    assert (r.room, r.basis, r.confidence) == ("kitchen", "occupied", 60)
    r = place("hall3", -50, on={"kitchen"}, bedrooms=("kitchen",), person_config=PersonConfig())
    assert r.room == "den"


def test_at_night_the_own_bedroom_is_the_last_guess():
    cfg = PersonConfig(bedroom="den")
    r = place("hall3", -50, person_config=cfg, night=True, bedrooms=("den",))
    assert (r.room, r.basis, r.confidence) == ("den", "night", 65)


def test_confidence_penalties():
    base = place("hall3", -50)
    assert (base.basis, base.confidence) == ("order", 35)
    assert place("hall3", None).confidence == 35 - 25
    assert place("hall3", -50, staleness="stale update").confidence == 35 - 20
    assert place("hall3", -50, staleness="stale signal").confidence == 35 - 10
    assert place("hall3", -50, staleness="stale ap").confidence == 35 - 5
    assert place("hall3", -50, staleness="ok").confidence == 35
    edge = place("hallway", -52)  # within 3 dB below the -50 floor of the band above
    assert (edge.room, edge.basis, edge.confidence) == ("den", "order", 35 - 10)
    assert place("hallway", -54).confidence == 35  # 4 dB below: no longer an edge


def test_confidence_never_drops_below_5():
    r = place("hall3", None, staleness="stale update")
    assert r.confidence == 5 and r.basis == "order"


def test_gathering_also_starts_from_the_rooms_named_in_gathers_from():
    on = {"binary_sensor.holiday": "on"}
    # The hallway needs its sensor, so nothing is left; the dining room is not a
    # candidate, but the hallway is named in gathers_from.
    r = place("hall2", -50, states=on)
    assert (r.room, r.basis, r.confidence) == ("great room", "context", 79)
    r = place("hall2", -50)
    assert (r.room, r.basis) == (None, "no_match")


def test_min_confidence_zero_changes_nothing():
    r = place("wc", -50)
    assert (r.room, r.basis, r.confidence) == ("wc1", "order", 35)


def test_a_result_below_min_confidence_names_no_room_but_keeps_what_it_found():
    ctx = make()
    ctx.settings = parse_settings({"settings": {"min_confidence": 40}})
    r = finder.place(ctx, "wc", -50)
    assert r.room is None
    assert (r.basis, r.confidence) == ("order", 35)
    assert r.candidates == ("wc1", "wc2")


def test_a_result_at_or_above_min_confidence_is_kept():
    ctx = make()
    ctx.settings = parse_settings({"settings": {"min_confidence": 35}})
    assert finder.place(ctx, "wc", -50).room == "wc1"
    ctx.settings = parse_settings({"settings": {"min_confidence": 36}})
    assert finder.place(ctx, "wc", -50).room is None


def test_min_confidence_counts_the_penalties():
    # A kitchen result on the weaker band has no signal penalty; without a signal it loses 25.
    ctx = make()
    ctx.settings = parse_settings({"settings": {"min_confidence": 70}})
    assert finder.place(ctx, "kitchen", -50).room == "kitchen"      # single, 85
    assert finder.place(ctx, "kitchen", None).room is None           # 85 - 25 = 60


# --- radio and penalty on a band --------------------------------------------


def _radio_ctx(**kw):
    from dataclasses import replace

    access_points = parse_access_points(
        {
            "access_points": {
                "hall10": {
                    "signal_bands": [
                        {"min": -60, "rooms": ["kitchen"]},
                        {"rooms": ["den"]},
                        {"radio": "6ghz", "min": -58, "rooms": ["stairs"], "penalty": 20},
                        {"radio": "6ghz", "min": -48, "rooms": ["den"]},
                    ]
                }
            }
        }
    )
    return replace(
        make(**kw),
        access_points=access_points,
        canonical=lambda name: name.strip().lower() if name else None,
    )


def test_place_checks_the_clients_radio_bands_together_with_the_plain_ones():
    ctx = _radio_ctx()
    assert finder.place(ctx, "hall10", -55).room == "kitchen"  # no radio: plain bands
    assert finder.place(ctx, "hall10", -55, "na").room == "kitchen"
    assert finder.place(ctx, "hall10", -55, "6e").room == "stairs"
    assert finder.place(ctx, "hall10", -45, "6e").room == "den"
    # weaker than every 6 GHz band that could take it: the plain bands, catch-all included
    assert finder.place(ctx, "hall10", -59, "6e").room == "kitchen"
    assert finder.place(ctx, "hall10", -70, "6e").room == "den"


def test_a_band_penalty_lowers_the_confidence_but_not_the_room():
    ctx = _radio_ctx()
    plain = finder.place(ctx, "hall10", -55, "na")
    penalised = finder.place(ctx, "hall10", -55, "6e")
    assert (plain.room, plain.confidence) == ("kitchen", 85)
    assert (penalised.room, penalised.basis, penalised.confidence) == ("stairs", "single", 65)
    assert finder.place(ctx, "hall10", -45, "6e").confidence == 85  # that band has none


def test_a_band_penalty_applies_to_every_basis_and_min_confidence_acts_on_it():
    from dataclasses import replace

    ctx = replace(
        _radio_ctx(on={"hallway"}),
        access_points=parse_access_points(
            {"access_points": {"hall10": {"signal_bands": [
                {"radio": "6ghz", "rooms": ["hallway"], "penalty": 30}]}}}
        ),
    )
    r = finder.place(ctx, "hall10", -55, "6e")
    assert (r.room, r.basis, r.confidence) == ("hallway", "sensor", 62)  # 92 - 30
    strict = replace(ctx, settings=replace(ctx.settings, min_confidence=70))
    r = finder.place(strict, "hall10", -55, "6e")
    assert (r.room, r.basis, r.confidence) == (None, "sensor", 62)  # too weak: Unknown


def test_an_empty_band_for_a_radio_is_unknown_for_that_radio_only():
    from dataclasses import replace

    ctx = replace(
        make(),
        access_points=parse_access_points(
            {
                "access_points": {
                    "hall10": {
                        "fallbacks": ["den"],
                        "signal_bands": [
                            {"radio": "6ghz", "min": -45, "rooms": ["den"]},
                            {"min": -52, "rooms": ["den", "kitchen"]},
                            {"radio": "6ghz", "min": -60, "rooms": [], "penalty": 90},
                            {"rooms": ["kitchen", "den"]},
                        ],
                    }
                }
            }
        ),
        canonical=lambda name: name.strip().lower() if name else None,
    )
    for signal in (-54, -58):
        r = finder.place(ctx, "hall10", signal, "6e")
        assert (r.room, r.basis, r.confidence, r.candidates) == (None, "no_match", 0, ())
    assert finder.place(ctx, "hall10", -48, "6e").candidates == ("den", "kitchen")
    assert finder.place(ctx, "hall10", -62, "6e").candidates == ("kitchen", "den")  # plain catch-all
    assert finder.place(ctx, "hall10", -54, "na").candidates == ("kitchen", "den")  # other radios


# --- single occupancy tie breaks: 6 GHz flag and most recent change ---------


def _bathroom(other, **kw):
    """Me and ``other`` on the same AP at the same signal, both inside the bathroom."""
    me = finder.Occupant("person.me", "hallway", -45)
    return place(
        "hallway", -45, on={"bathroom"}, person="person.me",
        inside={"bathroom": [me, other]}, **kw,
    )


def _holds(result):
    return result.room == "bathroom"


def test_equal_claims_end_with_the_person_name():
    assert not _holds(_bathroom(finder.Occupant("person.aa", "hallway", -45)))  # sorts first
    assert _holds(_bathroom(finder.Occupant("person.zz", "hallway", -45)))


def test_a_6ghz_client_now_off_6ghz_wins_an_equal_claim():
    me_flag = dict(six_ghz_capable=True, on_6ghz=False)
    first = finder.Occupant("person.aa", "hallway", -45)  # wins on the name alone
    assert _holds(_bathroom(first, **me_flag))
    theirs = finder.Occupant("person.zz", "hallway", -45, six_ghz_capable=True, on_6ghz=False)
    assert not _holds(_bathroom(theirs))  # they win although the name says me
    # Not on 6 GHz means off it now: a capable phone still on 6 GHz does not count.
    assert not _holds(_bathroom(first, six_ghz_capable=True, on_6ghz=True))
    never = finder.Occupant("person.zz", "hallway", -45, six_ghz_capable=False, on_6ghz=False)
    assert _holds(_bathroom(never))  # neither flagged: the name decides (zz sorts last)


def test_both_flagged_goes_on_to_the_most_recent_change():
    both = dict(six_ghz_capable=True, on_6ghz=False)
    theirs = finder.Occupant("person.zz", "hallway", -45, changed=200.0, **both)
    assert not _holds(_bathroom(theirs, changed=100.0, **both))  # they changed later
    assert _holds(_bathroom(theirs, changed=300.0, **both))  # I changed later


def test_the_most_recent_change_beats_the_name_and_a_missing_time_falls_to_the_name():
    first = finder.Occupant("person.aa", "hallway", -45, changed=100.0)
    assert _holds(_bathroom(first, changed=200.0))  # newer than aa, so mine
    assert not _holds(_bathroom(first, changed=None))  # unknown: the name (aa first)
    equal = finder.Occupant("person.aa", "hallway", -45, changed=100.0)
    assert not _holds(_bathroom(equal, changed=100.0))  # same time: the name


def test_the_signal_still_comes_before_the_flag():
    # The weaker signal blocks me even though I am flagged and newer.
    weaker = finder.Occupant("person.zz", "hallway", -50, changed=1.0)
    assert not _holds(_bathroom(weaker, six_ghz_capable=True, on_6ghz=False, changed=999.0))


def test_a_probe_keeps_a_room_while_its_evidence_stands_and_drops_it_when_gone():
    # must_be_on: bathroom needs its sensor
    r = finder.place(make(on={"bathroom"}), "hallway", -45, probe="bathroom")
    assert (r.room, r.basis) == ("bathroom", "probe")
    r = finder.place(make(), "hallway", -45, probe="bathroom")
    assert r.room is None
    # a room that is not must_be_on or single occupancy always stands
    assert finder.place(make(), "hallway", -45, probe="master bedroom").room == "master bedroom"


def test_a_probe_drops_a_single_occupancy_room_someone_else_holds():
    other = finder.Occupant("person.other", "hallway", -40.0)
    ctx = make(on={"bathroom"}, inside={"bathroom": [other]}, person="person.me")
    assert finder.place(ctx, "hallway", -45, probe="bathroom").room is None
    me = finder.Occupant("person.me", "hallway", -45.0)
    ctx = make(on={"bathroom"}, inside={"bathroom": [me]}, person="person.me")
    assert finder.place(ctx, "hallway", -45, probe="bathroom").room == "bathroom"


# --- guests hold single occupancy rooms (guests_hold_rooms) -----------------


def test_a_guest_is_just_another_occupant_with_the_same_tie_breaks():
    # A guest device in the bathroom, a person arriving on the same AP at the same signal:
    # the guest is already inside, so the person is held out (the rule for two people).
    guest = finder.Occupant("device_tracker.visitor", "hallway", -45, guest=True)
    me = finder.Occupant("person.me", "hallway", -45)
    held = place("hallway", -45, on={"bathroom"}, person="person.me", inside={"bathroom": [me, guest]})
    assert held.room != "bathroom"  # equal claim: the name decides ("device_tracker..." sorts before "person...")
    # The same for the guest as the one who is placed: identity is the tracker id.
    me_guest = finder.Occupant("device_tracker.visitor", "hallway", -45, guest=True)
    other = finder.Occupant("person.zz", "hallway", -45)
    kept = place(
        "hallway", -45, on={"bathroom"}, identity="device_tracker.visitor",
        inside={"bathroom": [me_guest, other]},
    )
    assert kept.room == "bathroom"


def test_ap_priority_decides_between_a_guest_and_a_person_either_way():
    # bathroom: primary AP hallway, secondary kitchen
    guest_primary = finder.Occupant("device_tracker.visitor", "hallway", -60, guest=True)
    person_secondary = finder.Occupant("person.me", "kitchen", -50)
    mine = place("kitchen", -50, on={"bathroom"}, person="person.me",
                 inside={"bathroom": [person_secondary, guest_primary]})
    assert mine.room != "bathroom"  # the guest is on the primary AP: a guest can hold a room against a person
    person_primary = finder.Occupant("person.me", "hallway", -60)
    guest_secondary = finder.Occupant("device_tracker.visitor", "kitchen", -50, guest=True)
    theirs = place("kitchen", -50, on={"bathroom"}, identity="device_tracker.visitor",
                   inside={"bathroom": [person_primary, guest_secondary]})
    assert theirs.room != "bathroom"  # and the person on the primary AP holds it against the guest


def test_two_guests_follow_the_same_rules_and_end_on_the_tracker_id():
    a = finder.Occupant("device_tracker.aaa", "hallway", -45, guest=True)
    b = finder.Occupant("device_tracker.bbb", "hallway", -45, guest=True)
    # b evaluates: a is inside and sorts first, so b is held out; a keeps the room.
    held = place("hallway", -45, on={"bathroom"}, identity="device_tracker.bbb", inside={"bathroom": [a, b]})
    kept = place("hallway", -45, on={"bathroom"}, identity="device_tracker.aaa", inside={"bathroom": [a, b]})
    assert held.room != "bathroom" and kept.room == "bathroom"


# --- hold_own_bedroom ---------------------------------------------------------


HOLD = {"settings": {"hold_own_bedroom": True}}
SLEEPER = PersonConfig(bedroom="master bedroom")


def _bedroom(hold: bool, current="master bedroom", cfg=SLEEPER, **kw):
    """Hallway AP strong band [hallway, bathroom, master bedroom]: the hallway sensor is on (someone else)."""
    ctx = make(on={"hallway"}, current_room=current, person="person.me", person_config=cfg, **kw)
    if hold:
        ctx = replace(ctx, settings=parse_settings(HOLD))
    return finder.place(ctx, "hallway", -45)


def test_without_the_setting_another_persons_hallway_pulls_a_sleeper_out_of_the_bedroom():
    r = _bedroom(False, unmoved=True)
    assert (r.room, r.basis) == ("hallway", "hints")


def test_the_own_gated_bedroom_is_held_while_the_client_has_not_moved():
    r = _bedroom(True, unmoved=True)
    assert (r.room, r.basis) == ("master bedroom", "bedroom")


def test_the_hold_ends_when_the_client_moved_or_the_room_is_not_the_current_one():
    assert _bedroom(True, unmoved=False).room == "hallway"  # signal, AP or radio moved
    assert _bedroom(True, current="bathroom", unmoved=True).room == "hallway"  # not in the bedroom now


def test_only_the_persons_own_bedroom_is_held_and_only_when_it_is_gated():
    other = PersonConfig(bedroom="guest bedroom")
    assert _bedroom(True, cfg=other, unmoved=True).room == "hallway"  # master bedroom is not theirs
    # den is their bedroom but has no gated_by: nothing is held there
    ungated = PersonConfig(bedroom="den")
    ctx = replace(
        make(on={"hallway"}, current_room="den", person="person.me", person_config=ungated, unmoved=True),
        settings=parse_settings(HOLD),
    )
    assert finder.place(ctx, "hallway", -70).room == "hallway"


def test_the_hold_never_brings_back_a_room_whose_sensor_is_off():
    ctx = replace(
        make(on=set(), current_room="master bedroom", person="person.me", person_config=SLEEPER, unmoved=True),
        settings=parse_settings(HOLD),
    )
    r = finder.place(ctx, "hallway", -45)
    assert r.room == "master bedroom" and r.basis != "bedroom"


# A band's own must_be_on: a strong signal can place someone in a room whose occupancy sensor is off.
def _band_ctx(bands, on=(), fallbacks=(), **kw):
    ap = {"access_points": {"hall10": {"signal_bands": bands, "fallbacks": list(fallbacks)}}}
    return replace(make(on=on, **kw), access_points=parse_access_points(ap))


STRONG_BYPASS = [
    {"min": -50, "rooms": ["hallway"], "must_be_on": False},
    {"rooms": ["hallway"]},
]


def test_a_band_with_must_be_on_false_places_in_a_room_whose_sensor_is_off():
    ctx = _band_ctx(STRONG_BYPASS)
    r = finder.place(ctx, "hall10", -45)  # the hallway sensor is off and must_be_on is true for the room
    assert (r.room, r.basis, r.confidence) == ("hallway", "single", 85)
    # the weaker band has no bypass: the room still needs its sensor
    r = finder.place(ctx, "hall10", -60)
    assert r.room is None
    r = finder.place(_band_ctx(STRONG_BYPASS, on={"hallway"}), "hall10", -60)
    assert (r.room, r.basis) == ("hallway", "sensor")


def test_the_band_penalty_lowers_the_confidence_of_a_bypassed_placement():
    bands = [{"min": -50, "rooms": ["hallway"], "must_be_on": False, "penalty": 20}, {"rooms": ["hallway"]}]
    r = finder.place(_band_ctx(bands), "hall10", -45)
    assert (r.room, r.basis, r.confidence) == ("hallway", "single", 65)


def test_must_be_on_true_on_a_band_forces_the_test_for_a_room_that_does_not_need_it():
    bands = [{"rooms": ["kitchen"], "must_be_on": True}]
    assert finder.place(_band_ctx(bands), "hall10", -45).room is None
    r = finder.place(_band_ctx(bands, on={"kitchen"}), "hall10", -45)
    assert (r.room, r.basis) == ("kitchen", "sensor")


def test_a_bypassed_room_is_not_hard_evidence_among_several_rooms():
    # hallway has no sensor reading, so it is only the first of the band's rooms, not a "hints" winner
    bands = [{"rooms": ["den", "hallway"], "must_be_on": False}]
    r = finder.place(_band_ctx(bands), "hall10", -45)
    assert (r.room, r.basis) == ("den", "order")
    r = finder.place(_band_ctx(bands, on={"hallway"}), "hall10", -45)
    assert (r.room, r.basis) == ("hallway", "hints")  # the sensor is on: real evidence


def test_a_band_bypass_does_not_reach_rooms_added_from_fallbacks():
    bands = [{"rooms": [], "must_be_on": False}]  # an empty band decides before fallbacks
    assert finder.place(_band_ctx(bands, fallbacks=["hallway"]), "hall10", -45).room is None
    bands = [{"min": -30, "rooms": ["den"], "must_be_on": False}]  # too weak a signal for the band
    r = finder.place(_band_ctx(bands, fallbacks=["hallway", "den"]), "hall10", -45)
    assert (r.room, r.basis) == ("den", "fallback")  # the hallway fallback still needs its sensor


def test_the_probe_keeps_a_person_in_a_bypassed_room_while_the_band_holds():
    ctx = _band_ctx(STRONG_BYPASS)
    assert finder.place(ctx, "hall10", -45, probe="hallway").room == "hallway"
    assert finder.place(ctx, "hall10", -60, probe="hallway").room is None
