"""Qualita' dei dati (F3): unita', mancanti, duplicati, anomalie, contatori cumulativi."""
from __future__ import annotations

import math

import pytest

from euri_core.quality import (
    Sample, UnitError, check_values, count_cycles, counter_delta, coverage, dedupe, freshness,
    integrate_power, parse_state, time_above, to_canonical,
)

H = 3600.0


@pytest.mark.parametrize("value,unit,quantity,expected", [
    (1.5, "kW", "power", 1500.0), (640, "W", "power", 640.0), (500, "Wh", "energy", 0.5),
    (2, "MWh", "energy", 2000.0), (250, "L", "volume", 0.25), (1, "m³", "volume", 1.0),
    (316, "mA", "current", 0.316), (68, "°F", "temperature", 20.0),
    (293.15, "K", "temperature", 20.0), (2, "min", "duration", 120.0),
])
def test_units_to_canonical(value, unit, quantity, expected):
    assert to_canonical(value, unit, quantity) == pytest.approx(expected)


@pytest.mark.parametrize("unit,quantity", [("kWh", "power"), ("W", "energy"), ("gal", "volume"),
                                           ("m³", "boh"), (None, "power")])
def test_wrong_or_unknown_units_are_errors(unit, quantity):
    with pytest.raises(UnitError):
        to_canonical(1.0, unit, quantity)


@pytest.mark.parametrize("state,expected", [("12.5", 12.5), ("unavailable", None),
                                            ("unknown", None), ("", None), ("nan", None),
                                            ("inf", None), ("abc", None), (None, None)])
def test_parse_state(state, expected):
    assert parse_state(state) == expected


def test_parse_binary():
    assert parse_state("on", quantity="binary") == 1.0
    assert parse_state("off", quantity="binary") == 0.0
    assert parse_state("heat", quantity="binary") is None


def test_dedupe_keeps_last_and_sorts():
    c = dedupe([Sample(2, 20), Sample(1, 10), Sample(2, 21), Sample(3, 30), Sample(3, 30)])
    assert [(s.ts, s.value) for s in c.samples] == [(1, 10), (2, 21), (3, 30)]
    assert c.duplicates == 2 and c.out_of_order == 1
    assert "duplicati:2" in c.flags


def test_coverage_counts_unavailable_and_mute_periods_as_gaps():
    s = [Sample(0, 100), Sample(H, None), Sample(2 * H, 100)]
    cov = coverage(s, 0, 4 * H, max_hold=H)
    assert cov.fraction == pytest.approx(0.5)            # ora 1 unavailable, ora 3 muta
    assert cov.gaps == ((H, 2 * H), (3 * H, 4 * H))


def test_coverage_uses_value_in_force_at_window_start():
    s = [Sample(-10, 5.0), Sample(1800, 6.0)]
    assert coverage(s, 0, H, max_hold=2 * H).fraction == 1.0


def test_integrate_power_exact_and_without_filling_gaps():
    s = [Sample(0, 1000), Sample(H, 2000), Sample(2 * H, None), Sample(3 * H, 0)]
    r = integrate_power(s, 0, 4 * H, max_hold=10 * H)
    assert r.value == pytest.approx(3.0)                 # 1 kWh + 2 kWh, buco non riempito
    assert r.coverage == pytest.approx(0.75) and "copertura_parziale" in r.flags


def test_time_above_and_cycles():
    s = [Sample(0, 0), Sample(100, 800), Sample(400, 20), Sample(500, 800), Sample(1300, 20),
         Sample(2500, 900), Sample(3000, 10)]
    assert time_above(s, 0, H, 50, max_hold=H) == pytest.approx(300 + 800 + 500)
    # la pausa di 100 s non e' una nuova accensione, quella di 1200 s si'
    assert count_cycles(s, 0, H, 50, min_off_s=600, max_hold=H) == 2


def test_counter_normal_reset_glitch_and_jump():
    normal = [Sample(i * H, 100 + i) for i in range(5)]
    assert counter_delta(normal).value == pytest.approx(4)
    reset = [Sample(0, 500), Sample(H, 501), Sample(2 * H, 0.5), Sample(3 * H, 1.5)]
    d = counter_delta(reset)
    assert d.value == pytest.approx(1 + 0.5 + 1) and d.resets == 1 and "azzeramento" in d.flags
    glitch = [Sample(0, 100), Sample(H, 101), Sample(2 * H, 100.9), Sample(3 * H, 102)]
    d = counter_delta(glitch)
    assert d.value == pytest.approx(2) and d.decreases == 1   # niente doppio conteggio
    jump = [Sample(0, 100), Sample(H, 101), Sample(H + 60, 900), Sample(2 * H, 901)]
    d = counter_delta(jump, max_rate_per_h=9)
    assert d.value == pytest.approx(2) and d.jumps == 1 and "salto_escluso" in d.flags


def test_counter_ignores_unavailable():
    s = [Sample(0, 10), Sample(H, None), Sample(2 * H, 12)]
    assert counter_delta(s).value == pytest.approx(2)


def test_check_values_bounds_steps_scale_and_stuck():
    volts = [Sample(i, v) for i, v in enumerate([2287, 2301, 2312, 2299])]
    a = check_values(volts, lo=190, hi=260)
    assert a.out_of_bounds == 4 and a.scale_suspect == "x10"
    temps = [Sample(i, v) for i, v in enumerate([20, 20.5, 35, 21])]
    assert check_values(temps, max_step=5).step_spikes == 2
    stuck = [Sample(i, 0.0) for i in range(24)]
    assert "valore_fermo:0" in check_values(stuck, lo=-20, hi=45, stuck_after=12).flags
    assert check_values(stuck[:5], stuck_after=12).flags == ()


def test_freshness():
    assert freshness(None, 100, max_age_s=10) == "mai_visto"
    assert freshness(95, 100, max_age_s=10) == "fresco"
    assert freshness(80, 100, max_age_s=10) == "vecchio"


def test_no_nan_leaks():
    r = integrate_power([], 0, H, max_hold=H)
    assert r.value == 0 and r.coverage == 0 and not math.isnan(r.value)
