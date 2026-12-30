"""Tre assi di fiducia (17/12/2026) e principio di precedenza del controllo manuale."""
from __future__ import annotations

import pytest

from euri_core.measure import (
    check_meter_reading, computation_from, make_quantity, reliability_from,
)
from euri_core.precedence import Change, classify_origin, may_euri_act

D = 86400.0


def test_source_reliability_and_computation_are_independent():
    # fonte alta, calcolo incompleto
    q = make_quantity("x", 5.0, "kWh", "calculated", declared="alta", coverage=0.5,
                      sources=("sensor:a",), method="m")
    assert q.assessment.reliability == "alta" and q.assessment.computation == "insufficiente"
    assert q.lower_bound and not q.usable
    # fonte bassa, calcolo completo
    q = make_quantity("y", 5.0, "kWh", "measured", declared="bassa", coverage=1.0,
                      sources=("sensor:b",), method="m")
    assert q.assessment.reliability == "bassa" and q.assessment.computation == "completo"
    assert q.assessment.interpretation == "observation"


def test_estimates_and_anomalies_lower_reliability():
    assert reliability_from("estimated", declared="alta")[0] == "media"
    rel, why = reliability_from("measured", declared="alta", flags=("scala_sospetta:x10",))
    assert rel == "bassa" and "anomalie" in why[0]


@pytest.mark.parametrize("cov,flags,expected", [
    (None, (), "non_calcolabile"), (1.0, (), "completo"), (0.99, ("salto_escluso:1",), "parziale"),
    (0.9, (), "parziale"), (0.5, (), "insufficiente")])
def test_computation_levels(cov, flags, expected):
    assert computation_from(cov, flags) == expected


def test_estimates_are_never_shown_as_lower_bounds():
    q = make_quantity("gas", 3.0, "m³", "estimated", declared="media", coverage=0.85,
                      sources=("sensor:g",), method="m")
    assert not q.lower_bound


def test_meter_readings_by_people_can_be_wrong():
    prev = [(0.0, 1000.0), (D, 1006.0)]
    assert check_meter_reading(1012.0, 2 * D, prev, max_per_day=25).status == "ok"
    bad = check_meter_reading(1001.0, 2 * D, prev, max_per_day=25)
    assert bad.status == "sospetta" and "inferiore" in bad.reasons[0]
    fat = check_meter_reading(1106.0, 2 * D, prev, max_per_day=25)      # 100 m³ in un giorno
    assert fat.status == "sospetta" and "implausibile" in fat.reasons[0]
    late = check_meter_reading(1010.0, 0.5 * D, prev, max_per_day=25)     # tra due letture
    assert late.status == "sospetta" and any("successiva" in r for r in late.reasons)
    assert check_meter_reading(-1, 3 * D, [], max_per_day=25).status == "sospetta"


@pytest.mark.parametrize("kw,expected", [
    ({"user_id": "u1"}, "manuale"),
    ({"user_id": "euri", "euri_user_ids": ["euri"]}, "euri"),
    ({"context_event_type": "automation_triggered"}, "automazione"),
    ({"user_id": "u1", "context_event_type": "script_started"}, "automazione"),
    ({"parent_id": "p"}, "automazione"),
    ({"physical_device": True}, "dispositivo"),
    ({}, "sconosciuta"),
])
def test_classify_origin(kw, expected):
    assert classify_origin(**kw) == expected


@pytest.mark.parametrize("origin", ["manuale", "dispositivo", "sconosciuta"])
def test_manual_control_always_wins(origin):
    ch = [Change("climate.valvola_corridoio", 1000.0, origin, "setpoint 20 -> 19")]
    d = may_euri_act("climate.valvola_corridoio", ch, 1000.0 + 3600, hold_s=6 * 3600)
    assert not d.allowed and d.hold_until == 1000.0 + 6 * 3600
    later = may_euri_act("climate.valvola_corridoio", ch, 1000.0 + 7 * 3600, hold_s=6 * 3600)
    assert later.allowed and not later.may_execute_without_confirm     # solo proposta


def test_automation_changes_do_not_block_and_other_entities_are_independent():
    ch = [Change("climate.valvola_corridoio", 1000.0, "automazione"),
          Change("climate.valvola_camera_saverio", 1000.0, "manuale")]
    assert may_euri_act("climate.valvola_corridoio", ch, 1001.0).allowed
    assert not may_euri_act("climate.valvola_camera_saverio", ch, 1001.0).allowed
    future = [Change("climate.valvola_corridoio", 5000.0, "manuale")]
    assert may_euri_act("climate.valvola_corridoio", future, 1001.0).allowed
