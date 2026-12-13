"""How often the room finder runs for a client. Pure, no Home Assistant imports.

A client whose signal, access point and radio have not changed (the signal
only counts when it moves by ``throttle_signal_delta`` dB or more) is told
the same thing again and again, so the finder runs for it less often the
older that is. Every change runs it at once; see ``sensor.py``.

``interval`` turns the age into the shortest time between two runs:

  age below the first step    0 (every trigger runs it)
  otherwise                   the ``every`` of the last step whose ``after``
                              the age has reached, times ``stale_night_factor``
                              at night, times ``throttle_power_save_factor``
                              while the access point sees the client in power
                              save, but never more than ``throttle_max``.
"""

from __future__ import annotations

from .settings import Settings


def interval(age: float | None, settings: Settings, night: bool, power_save: bool) -> float:
    """Return the shortest number of seconds between two runs, 0 for no limit."""
    if age is None or not settings.throttle_steps:
        return 0.0
    every = 0.0
    for after, step in settings.throttle_steps:
        if age >= after:
            every = step
    if every <= 0:
        return 0.0
    if night:
        every *= settings.stale_night_factor
    if power_save:
        every *= settings.throttle_power_save_factor
    if settings.throttle_max > 0:
        every = min(every, settings.throttle_max)
    return every
