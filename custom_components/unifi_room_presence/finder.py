"""Where a connected tracker is, from the access point, signal and the rooms.

Pure, no Home Assistant imports. This is the room finder of the macro it
replaces, from the AP and signal zone on (the earlier steps, a sighting, not
home and the radio rule, are in ``room.py``). A pool of candidate rooms starts
as the band the signal falls in and is narrowed step by step; a step that
leaves exactly one room decides, and the step it was decided in is the basis.
The exception is a single occupancy room that someone else holds: it is never
given to a second person, even when it is the only room left (after the gates,
as a lone candidate, or as a fallback), and the finder carries on without it:

  3  must_be_on, then gates       sensor, gate, pruned, single
  4  single occupancy             pruned, claim
  5  sighting hints, fallbacks    hints, fallback
  6  special purpose              context
  7  loiter (empty pool only)     loiter, no_match
  8  habits                       habit
     own bedroom (setting)        bedroom
  9  hints                        hints
  10 occupied                     occupied, night
  11 order                        order
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass

from .access_points import AccessPointConfig, lookup, match_band
from .people import PersonConfig
from .room import RoomResult
from .rooms import Gate, RoomsConfig, state_text
from .settings import Settings

BASE_CONFIDENCE = {
    "sensor": 92, "claim": 92, "single": 85, "pruned": 85, "hints": 80,
    "context": 79, "habit": 75, "gate": 70, "night": 65, "occupied": 60,
    "bedroom": 72, "loiter": 55, "fallback": 50, "order": 35,
}
PENALTY_NO_SIGNAL = 25
PENALTY_EDGE = 10
PENALTY_GATE_BYPASSED = 5
# By how stale the client's data is (staleness.py); the limits are settings.
PENALTY_STALE = {"stale update": 20, "stale signal": 10, "stale ap": 5}


def _key(name: str | None) -> str:
    return (name or "").strip().casefold()


@dataclass(frozen=True)
class Occupant:
    """Someone in a room, and the access point and signal they are on."""

    # A person entity, or with guests_hold_rooms the entity id of a guest device.
    person: str
    ap_area: str | None = None
    signal: float | None = None
    # The tracker has been seen on 6 GHz, and is on 6 GHz now (tie break for a
    # single occupancy room).
    six_ghz_capable: bool = False
    on_6ghz: bool = False
    # When the client's signal or access point last differed (epoch seconds,
    # ClientSeen.changed), None if unknown.
    changed: float | None = None
    guest: bool = False


@dataclass
class Context:
    """Everything the finder reads, as plain data and callables."""

    rooms: RoomsConfig
    settings: Settings
    access_points: Mapping[str, AccessPointConfig]
    canonical: Callable[[str], str | None]
    sensor_on: Callable[[str], bool]
    # Seconds since the room's occupancy sensor last changed, None if unknown.
    sensor_age: Callable[[str], float | None]
    # The state of any entity, None if it does not exist.
    entity_state: Callable[[str], str | None]
    # Everyone in a room, this person included if they are there.
    inside: Callable[[str], Sequence[Occupant]]
    person: str | None = None
    # Who this client is for the single occupancy rules when it is no person: the
    # entity id of its tracker (a guest device, with guests_hold_rooms).
    identity: str = ""
    person_config: PersonConfig | None = None
    bedrooms: Collection[str] = ()       # the bedroom of every person
    night: bool = False
    current_room: str | None = None      # this sensor's last room
    current_age: float | None = None     # seconds since it changed
    staleness: str = "ok"                # staleness.py: ok, stale update, stale signal, stale ap
    # Rooms of the person's sightings, best first (the hint step, 5).
    hint_rooms: Sequence[str] = ()
    # This client, for the single occupancy tie breaks (see Occupant).
    six_ghz_capable: bool = False
    on_6ghz: bool = False
    changed: float | None = None
    # The client's AP, radio and signal have not moved since this sensor last
    # ran the finder (hold_own_bedroom).
    unmoved: bool = False


def _result(
    room: str | None, why: str, candidates: Sequence[str], *, has_signal: bool,
    edge: bool, staleness: str, bypassed: bool, minimum: int = 0, band_penalty: int = 0,
) -> RoomResult:
    if why == "no_match":
        return RoomResult(room=None, basis=why, confidence=0, candidates=tuple(candidates))
    penalty = 0 if has_signal else PENALTY_NO_SIGNAL
    if edge and why not in ("sensor", "claim"):
        penalty += PENALTY_EDGE
    penalty += band_penalty
    penalty += PENALTY_STALE.get(staleness, 0)
    if bypassed:
        penalty += PENALTY_GATE_BYPASSED
    confidence = min(max(BASE_CONFIDENCE.get(why, 50) - penalty, 5), 100)
    if confidence < minimum:
        # Too weak to name a room (settings: min_confidence). The basis, the
        # confidence and the candidates stay, so the guess can still be looked at.
        return RoomResult(None, basis=why, confidence=confidence, candidates=tuple(candidates))
    return RoomResult(room, basis=why, confidence=confidence, candidates=tuple(candidates))


def place(
    ctx: Context,
    ap_area: str | None,
    signal: float | None,
    radio: str | None = None,
    probe: str | None = None,
) -> RoomResult | None:
    """Return the room for a signal on the AP in ``ap_area``.

    None when the AP's area has no configuration, so that the caller can fall
    back to the area itself. The result has no AP fields; the caller adds them.

    With ``probe`` set to a room nothing is decided: the result has that room
    (basis ``probe``) while the room is still possible, and no room once its
    evidence is gone: a ``must_be_on`` room whose sensor is off, or a single
    occupancy room that someone else holds. The throttle uses this to keep a
    client in its room between two runs (sensor.py).
    """
    config = lookup(ctx.access_points, ap_area, canonical=ctx.canonical)
    if config is None:
        return None
    has_signal = signal is not None
    sig = signal if signal is not None else 0.0
    match = match_band(config, sig, radio)
    if match is not None and not match.rooms:
        # An empty band (rooms: []): nothing is possible at this signal, so no
        # room and no guessing; unlike a signal no band reaches, which goes on
        # to the fallbacks, hints and the later steps.
        return RoomResult(None, basis="no_match", confidence=0, candidates=())
    cands = list(match.rooms) if match else []
    edge = bool(match and match.edge)
    band_penalty = match.penalty if match else 0
    band_must_be_on = match.must_be_on if match else None
    band_keys = {_key(r) for r in cands}
    rooms, settings = ctx.rooms, ctx.settings

    def must_be_on(name: str) -> bool:
        # A band's own must_be_on decides for the rooms of that band (false:
        # the sensor is not needed there, true: it is); rooms added from
        # elsewhere (fallbacks, hints) keep their own setting.
        if band_must_be_on is not None and _key(name) in band_keys:
            return band_must_be_on
        cfg = rooms.get(name)
        return cfg is not None and cfg.must_be_on

    def single(name: str) -> bool:
        cfg = rooms.get(name)
        return cfg is not None and cfg.single_occupancy

    person_cfg = ctx.person_config
    avoid = {_key(r) for r in (person_cfg.almost_never if person_cfg else ())}
    if ctx.night and person_cfg:
        avoid |= {_key(r) for r in person_cfg.night_avoid}
    own = _key(person_cfg.bedroom) if person_cfg and person_cfg.bedroom else ""
    theirs = {_key(b) for b in ctx.bedrooms if b} - {own}
    who = ctx.person or ctx.identity

    bypassed_rooms: set[str] = set()

    def done(room: str | None, why: str) -> RoomResult:
        return _result(
            room, why, cands, has_signal=has_signal, edge=edge, staleness=ctx.staleness,
            bypassed=_key(room) in bypassed_rooms if room else False,
            minimum=settings.min_confidence, band_penalty=band_penalty,
        )

    ap_key = _key(ap_area)

    def held_by_other(room: str) -> bool:
        """Return True when someone else holds this single occupancy room.

        The person on the access point listed in ``ap_priority`` wins, then the
        one already inside, then (on the same access point) the weaker signal.
        When that is still equal: a client that has been seen on 6 GHz and is
        not on 6 GHz now wins (it has left the 6 GHz cells, so it is more
        likely in a room they do not cover); then the one whose signal or access
        point changed most recently (the likelier mover; a phone that sends the
        same values again has not moved); and last the person's name, so the answer is stable.
        """
        cfg = rooms.get(room)
        if cfg is None or not cfg.single_occupancy:
            return False
        primary = {_key(a) for a in cfg.ap_primary}
        secondary = {_key(a) for a in cfg.ap_secondary}

        def rank(area: str | None) -> int:
            return 2 if _key(area) in primary else (1 if _key(area) in secondary else 0)

        inside = ctx.inside(room)
        inside_ids = {o.person for o in inside}
        mine = rank(ap_area)
        held = False
        for other in inside:
            if other.person == who:
                continue
            theirs_rank = rank(other.ap_area)
            if theirs_rank > mine:
                held = True
            elif theirs_rank < mine:
                pass
            elif who not in inside_ids:
                held = True
            else:
                other_sig = int(other.signal) if other.signal is not None else 0
                if _key(other.ap_area) == ap_key and other_sig != sig:
                    if other_sig < sig:
                        held = True
                    continue
                mine_off_6 = ctx.six_ghz_capable and not ctx.on_6ghz
                theirs_off_6 = other.six_ghz_capable and not other.on_6ghz
                if mine_off_6 != theirs_off_6:
                    if theirs_off_6:
                        held = True
                elif (
                    ctx.changed is not None
                    and other.changed is not None
                    and ctx.changed != other.changed
                ):
                    if other.changed > ctx.changed:
                        held = True
                elif other.person < who:
                    held = True
        return held

    if probe is not None:
        still = (not must_be_on(probe) or ctx.sensor_on(probe)) and not (
            single(probe) and held_by_other(probe)
        )
        return RoomResult(
            probe if still else None, basis="probe", confidence=0, candidates=tuple(cands)
        )

    # 3. must_be_on pruning: removes candidates, never adds
    pool = [r for r in cands if not must_be_on(r) or ctx.sensor_on(r)]

    # 3. Transit gates, applied to what is left
    gates: dict[str, tuple[Gate, ...]] = {
        _key(c.name): c.gated_by for c in rooms if c.gated_by
    }

    def gate_open(gate: Gate) -> bool:
        margin = gate.margin if gate.margin is not None else settings.gate_margin
        age = ctx.sensor_age(gate.room)
        return ctx.sensor_on(gate.room) or (age is not None and age < margin)

    cur = _key(ctx.current_room) if ctx.current_room else ""
    pool_keys = {_key(r) for r in pool}
    if cur in gates and ctx.current_age is not None:
        # Trap release: a person placed in a closed gated room is held there.
        # The hold ends, for this evaluation, once they have been there for the
        # shortest trap_after of the room's gates with no gate open, and
        #  - the evidence no longer includes the room, or
        #  - it is a room they almost never use (almost_never, and night_avoid
        #    at night) and the pool has a candidate they do not avoid.
        # All gates are then skipped, like for a person with no room. Nothing is
        # stored: the check is made again every time, and the age only restarts
        # when the room changes.
        releasable = cur not in pool_keys or (
            cur in avoid and any(_key(r) not in avoid for r in pool)
        )
        if releasable:
            trap_after = min(
                g.trap_after if g.trap_after is not None else settings.gate_trap_after
                for g in gates[cur]
            )
            if ctx.current_age >= trap_after and not any(gate_open(g) for g in gates[cur]):
                cur = ""
    blocked: set[str] = set()
    stuck: set[str] = set()
    for room_key, room_gates in gates.items():
        opened = any(gate_open(g) for g in room_gates)
        kids = {k for k, other in gates.items() if any(_key(g.room) == room_key for g in other)}
        if not opened and cur in ("", "unknown"):
            bypassed_rooms.add(room_key)
        if not opened and cur not in ("", "unknown"):
            if cur == room_key:
                stuck = {room_key} | kids | {_key(g.room) for g in room_gates}
            elif cur not in kids:
                blocked.add(room_key)
    before = len(pool)
    pool = [r for r in pool if _key(r) not in blocked and (not stuck or _key(r) in stuck)]
    if len(pool) == 1 and held_by_other(pool[0]):
        # Not a decision after all: a single occupancy room someone else holds
        # is never given to a second person, however the pool got down to it
        # (a closed gate that holds the person in it included). Carry on
        # without it; an empty pool goes to the fallbacks below.
        pool = []
    if len(pool) == 1:
        only = pool[0]
        if before > 1:
            why = "gate"
        elif must_be_on(only):
            why = "sensor"
        else:
            why = "single" if len(cands) == 1 else "pruned"
        return done(only, why)

    # 4. Single occupancy: removes rooms someone else holds, never adds
    if pool:
        kept: list[str] = [r for r in pool if not held_by_other(r)]
        pool = kept
        if len(pool) == 1:
            if not single(pool[0]):
                return done(pool[0], "pruned")
            if _key(pool[0]) not in avoid:
                return done(pool[0], "claim")

    # 5. Sightings used as hints. With several rooms left, the rooms of the
    # person's sightings narrow the pool, if any of them is in it.
    if len(pool) > 1 and ctx.hint_rooms:
        order = {_key(h): i for i, h in enumerate(ctx.hint_rooms)}
        narrowed = sorted((r for r in pool if _key(r) in order), key=lambda r: order[_key(r)])
        if narrowed:
            pool = narrowed
            if len(pool) == 1:
                return done(pool[0], "hints")

    # 5. Fallbacks, only for an empty pool: the rooms of the person's
    # sightings first, then those of the access point.
    if not pool:
        for r in (*ctx.hint_rooms, *config.fallbacks):
            if (
                (not must_be_on(r) or ctx.sensor_on(r))
                and _key(r) not in blocked
                and (not stuck or _key(r) in stuck)
                and not held_by_other(r)
                and _key(r) not in {_key(p) for p in pool}
            ):
                pool.append(r)
        if len(pool) == 1:
            return done(pool[0], "fallback")

    # 6. Special purpose rooms
    for special in (c for c in rooms if c.special_purpose):
        active = ctx.entity_state(special.special_purpose.active_when) == "on"
        in_pool = [r for r in pool if _key(r) == _key(special.name)]
        if not pool:
            gather = special.special_purpose.gathers_in
            gather_from = {_key(special.name)} | {
                _key(r) for r in special.special_purpose.gathers_from
            }
            if active and gather and any(_key(r) in gather_from for r in cands):
                return done(gather, "context")
        elif len(pool) > 1 and not active and in_pool:
            pool = [r for r in pool if _key(r) != _key(special.name)]
            if len(pool) == 1:
                return done(pool[0], "context")

    # 7. Loiter, only for an empty pool: keep a recent room of that kind
    if not pool:
        current = rooms.get(ctx.current_room)
        if (
            current is not None
            and current.loiter
            and ctx.current_age is not None
            and ctx.current_age < settings.loiter_hold
        ):
            return done(ctx.current_room, "loiter")
        return done(None, "no_match")

    # 8. Habits: avoided rooms are pruned, never the last room
    kept = [r for r in pool if _key(r) not in avoid]
    if kept and len(kept) < len(pool):
        pool = kept
        if len(pool) == 1:
            return done(pool[0], "habit")

    # Own bedroom (setting hold_own_bedroom): a person who has not moved keeps
    # their own bedroom while it is still possible, if it is a gated room.
    # Without it the first room of the pool with hard evidence (the next step)
    # wins, and another person's sensor trip (the hallway the bedroom is gated
    # by) pulls them out of a bedroom whose own sensor only follows the lights,
    # until their signal moves or the sensor is off again.
    if (
        settings.hold_own_bedroom and ctx.unmoved and own and len(pool) > 1
        and _key(ctx.current_room) == own and own in gates
        and any(_key(r) == own for r in pool)
    ):
        return done(ctx.current_room, "bedroom")

    # 9. Hints: the first room with hard evidence
    for r in pool:
        cfg = rooms.get(r)
        if cfg is None:
            continue
        if (cfg.must_be_on and ctx.sensor_on(r)) or any(
            ctx.entity_state(h.entity) is not None
            and state_text(ctx.entity_state(h.entity)) == h.state
            for h in cfg.hints
        ):
            return done(r, "hints")

    # Rank: own bedroom, then everything else, then other people's bedrooms
    if len(pool) > 1:
        pool = (
            [r for r in pool if _key(r) == own]
            + [r for r in pool if _key(r) != own and _key(r) not in theirs]
            + [r for r in pool if _key(r) in theirs]
        )

    # 10. Occupied: the first room whose sensor is on, never another's bedroom
    for r in pool:
        if _key(r) not in theirs and ctx.sensor_on(r):
            return done(r, "occupied")
    if ctx.night and own:
        for r in pool:
            if _key(r) == own:
                return done(r, "night")

    # 11. Order: the first ranked room
    return done(pool[0], "order")
