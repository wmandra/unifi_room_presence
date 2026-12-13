"""How old the data about a client is. Pure, no Home Assistant imports.

Three times are kept for each client, in memory only (a reload starts them
again): the last report from the controller, the last time its ``signal``
differed from the one before, and the last time its ``ap_mac`` did. A report
does not mean that the values changed, so a quiet client (nobody moves, the
controller sends the same signal again) is told apart from a client that sends
nothing.

``status`` turns them into one word, the first that applies:

  stale update   no report for ``stale_update_after`` seconds
  stale signal   the signal has not differed for ``stale_signal_after`` seconds
  stale ap       the AP has not differed for ``stale_ap_after`` seconds
  ok             none of these

A limit of 0 turns its check off. At night every limit is multiplied by
``stale_night_factor``. ``signal_frozen`` is the harder case: reports keep
coming but the signal has not differed for ``max_stale_signal`` seconds, which
is too long to trust it. It is never true at night.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .settings import Settings

OK = "ok"
STALE_UPDATE = "stale update"
STALE_SIGNAL = "stale signal"
STALE_AP = "stale ap"
STALENESS_STATES = (OK, STALE_UPDATE, STALE_SIGNAL, STALE_AP)


@dataclass
class ClientSeen:
    """When the controller last reported a client, and when its values last differed."""

    report: float | None = None
    signal_changed: float | None = None
    ap_changed: float | None = None
    radio_changed: float | None = None
    # When the AP or the radio differed, or the signal moved by the throttle's
    # delta or more since it last did (a small wobble does not count). This is
    # the age the room finder's throttle goes by (throttle.py).
    moved: float | None = None
    _signal: Any = None
    _ap: Any = None
    _radio: Any = None
    _moved_signal: Any = None
    _moved_ap: Any = None
    _moved_radio: Any = None
    _started: bool = False

    @property
    def changed(self) -> float | None:
        """When the signal or the AP last differed (the later of the two), None if unknown.

        Unlike ``report``, this does not move while a quiet client sends the
        same values again, so it tells who has moved from who has not.
        """
        times = [
            t for t in (self.signal_changed, self.ap_changed, self.radio_changed)
            if t is not None
        ]
        return max(times) if times else None

    def reset(
        self, now: float, ap_mac: Any = None, signal: Any = None, radio: Any = None
    ) -> None:
        """Start again: everything is as new as ``now`` (a client that has just connected)."""
        self.report = self.signal_changed = self.ap_changed = now
        self.radio_changed = self.moved = now
        self._ap, self._signal, self._started = ap_mac, signal, True
        self._radio, self._moved_signal = radio, signal
        self._moved_ap, self._moved_radio = ap_mac, radio

    def observe(
        self,
        now: float,
        ap_mac: Any,
        signal: Any,
        reported: float | None = None,
        radio: Any = None,
        delta: float = 0.0,
    ) -> None:
        """Take a report: note it, and note which of the two values differ.

        ``reported`` is when the controller says it last saw the client, for the
        very first report only (after a reload); the changes start at ``now``.
        """
        if not self._started:
            self.reset(now, ap_mac, signal, radio)
            if isinstance(reported, (int, float)) and 0 < reported <= now:
                self.report = float(reported)
            return
        self.report = now
        if signal != self._signal:
            self._signal, self.signal_changed = signal, now
        if ap_mac != self._ap:
            self._ap, self.ap_changed = ap_mac, now
        if radio != self._radio:
            self._radio, self.radio_changed = radio, now
        moved = False
        if self._moved_ap != ap_mac or self._moved_radio != radio:
            moved = True
        else:
            try:
                moved = abs(float(signal) - float(self._moved_signal)) >= max(delta, 1e-9)
            except (TypeError, ValueError):
                moved = signal != self._moved_signal
        if moved:
            self.moved = now
            self._moved_signal, self._moved_ap, self._moved_radio = signal, ap_mac, radio

    def observe_raw(
        self, now: float, raw: Mapping[str, Any], first: bool = False, delta: float = 0.0
    ) -> None:
        """``observe`` with the values of the controller's client record."""
        self.observe(
            now, raw.get("ap_mac"), raw.get("signal"),
            reported=raw.get("last_seen") if first else None,
            radio=raw.get("radio"), delta=delta,
        )


def status(seen: ClientSeen, now: float, settings: Settings, night: bool) -> str:
    """Return the staleness of a client: ``ok``, ``stale update``, ``stale signal`` or ``stale ap``."""
    factor = settings.stale_night_factor if night else 1.0
    for word, since, limit in (
        (STALE_UPDATE, seen.report, settings.stale_update_after),
        (STALE_SIGNAL, seen.signal_changed, settings.stale_signal_after),
        (STALE_AP, seen.ap_changed, settings.stale_ap_after),
    ):
        if limit > 0 and since is not None and now - since > limit * factor:
            return word
    return OK


def signal_frozen(seen: ClientSeen, now: float, settings: Settings, night: bool) -> bool:
    """Return True if the signal is too old to trust although reports keep coming."""
    limit = settings.max_stale_signal
    return (
        limit > 0
        and not night
        and seen.signal_changed is not None
        and now - seen.signal_changed > limit
        and (settings.stale_update_after <= 0 or status(seen, now, settings, night) != STALE_UPDATE)
    )
