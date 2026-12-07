"""Distance from an access point, from the signal strength.

Pure helpers, no Home Assistant imports. The log-distance path loss model, as
the macro it replaces: ``d = 10 ** ((a - signal) / (10 * n))`` where ``a`` is the
expected signal at one metre and ``n`` the path loss exponent. A 2.4 GHz radio
loses about 7 dB less at one metre than 5 GHz, so ``a`` is raised by 7 dB there.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

BOOST_2_4GHZ = 7.0
MIN_METRES = 0.9
MAX_METRES = 30.0
WEAK_SIGNAL = -67.0  # the controller's usual minimum RSSI

BANDS = {"ng": "2.4G", "na": "5G", "6e": "6G"}


@dataclass(frozen=True)
class Distance:
    """An estimate and how far to trust it."""

    metres: float
    confidence: str  # "ok" or "low"
    band: str
    reference: float  # the ``a`` used, with the band boost and the correction
    exponent: float


def estimate(
    signal: Any,
    radio: str | None,
    reference: float,
    exponent: float,
    correction: float = 0.0,
) -> Distance | None:
    """Return the distance for a signal in dBm, or None without a usable signal.

    ``reference`` is the access point's signal at one metre (5 GHz), ``exponent``
    its path loss exponent, ``correction`` the device's offset in dB (positive:
    this device reads stronger than typical). The distance is kept between 0.9
    and 30 m and rounded to 0.1. Confidence is low on 2.4 GHz, at or below
    -67 dBm, and where the estimate went past the 30 m cap.
    """
    try:
        level = float(signal)
    except (TypeError, ValueError):
        return None
    if exponent <= 0:
        return None
    boosted = radio == "ng"
    a = reference + (BOOST_2_4GHZ if boosted else 0.0) + correction
    raw = 10 ** ((a - level) / (10 * exponent))
    metres = round(min(max(raw, MIN_METRES), MAX_METRES), 1)
    low = boosted or level < WEAK_SIGNAL or raw > MAX_METRES
    return Distance(
        metres, "low" if low else "ok", BANDS.get(radio or "", "5G"), a, exponent
    )
