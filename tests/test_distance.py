"""Unit tests for the distance estimate."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_PATH = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "unifi_room_presence"
    / "distance.py"
)
_SPEC = importlib.util.spec_from_file_location("distance", _PATH)
distance = importlib.util.module_from_spec(_SPEC)
sys.modules["distance"] = distance
_SPEC.loader.exec_module(distance)


def est(signal, radio="na", a=-40, n=3.0, corr=0.0):
    return distance.estimate(signal, radio, a, n, corr)


def test_one_decade_per_ten_n_db():
    # 30 dB below the reference with n = 3 is exactly 10 m.
    d = est(-70)
    assert d.metres == 10.0
    assert d.confidence == "low"  # -70 is below the -67 floor
    assert est(-67).metres == 7.9 and est(-67).confidence == "ok"


def test_close_range_is_kept_at_the_minimum():
    assert est(-30).metres == 0.9
    assert est(-40).metres == 1.0


def test_far_is_capped_and_low_confidence():
    d = est(-100)
    assert d.metres == 30.0 and d.confidence == "low"


def test_2_4ghz_adds_7_db_and_is_low_confidence():
    d = est(-60, radio="ng")
    assert d.reference == -33.0
    assert d.band == "2.4G" and d.confidence == "low"
    assert d.metres == round(10 ** ((-33 + 60) / 30), 1)


def test_correction_shifts_the_reference():
    plain = est(-55)
    stronger = est(-55, corr=6)
    assert stronger.reference == -34.0
    assert stronger.metres > plain.metres  # reads stronger, so is judged further away


def test_bands_are_named():
    assert est(-50, radio="na").band == "5G"
    assert est(-50, radio="6e").band == "6G"
    assert est(-50, radio=None).band == "5G"


def test_no_usable_signal():
    assert est(None) is None
    assert est("weak") is None
    assert distance.estimate(-50, "na", -40, 0) is None
    assert est("-50").metres == est(-50).metres  # numbers as text are fine
