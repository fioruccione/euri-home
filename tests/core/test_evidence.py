"""Regole di indipendenza e promozione delle evidenze (§3.4 v0.2), con esempi della casa."""
from __future__ import annotations

import pytest

from euri_core.contracts import Evidence
from euri_core.evidence import (
    EvidenceContext, LineageError, LineageNode, check_acyclic, promotion_decision,
    quote_is_supported, resolve_origin, statistic_matches, validate_turn_evidence,
)

# Catena reale: il costo del gas deriva dalla stima, che e' una stima della caldaia.
LINEAGE = {n.source_id: n for n in [
    LineageNode("sensor:switch.caldaia_2_piano", None, is_primary=True),
    LineageNode("sensor:sensor.gas_stimato", "sensor:switch.caldaia_2_piano", True, is_estimate=True),
    LineageNode("sensor:sensor.gas_stimato_cost", "sensor:sensor.gas_stimato", True),
    LineageNode("sensor:sensor.cucina_climatizzatore_potenza", None, is_primary=True),
    LineageNode("sensor:sensor.climatizzatore_energia", "sensor:sensor.cucina_climatizzatore_potenza", True),
    LineageNode("reading:r1", None, is_primary=True),
    LineageNode("turn:t1", None, is_primary=True),
    LineageNode("turn:t2", None, is_primary=True),
    LineageNode("turn:t3", None, is_primary=True),
    LineageNode("analysis:a1", None, is_primary=False),
]}


def ctx(**kw):
    return EvidenceContext(lineage=LINEAGE, **kw)


def turn(ref, actor):
    return Evidence("turn", f"turn:{ref}", actor=actor, quote="in casa si sta bene")


def test_derived_sensor_resolves_to_physical_origin_and_stays_estimate():
    node = resolve_origin("sensor:sensor.gas_stimato_cost", LINEAGE)
    assert node.source_id == "sensor:switch.caldaia_2_piano" and node.is_estimate


def test_lineage_cycle_and_unknown_fail_closed():
    bad = dict(LINEAGE)
    bad["sensor:a"] = LineageNode("sensor:a", "sensor:b", True)
    bad["sensor:b"] = LineageNode("sensor:b", "sensor:a", True)
    with pytest.raises(LineageError):
        resolve_origin("sensor:a", bad)
    with pytest.raises(LineageError):
        resolve_origin("sensor:inesistente", LINEAGE)


def test_same_person_repeating_counts_once():
    d = promotion_decision("m", [turn("t1", "silvio"), turn("t2", "silvio")], ctx())
    assert not d.promote and d.counted_origins == ("actor:silvio",)


def test_two_people_count_twice():
    d = promotion_decision("m", [turn("t1", "silvio"), turn("t2", "flora")], ctx())
    assert d.promote and d.reason == "due origini primarie distinte"


def test_cost_estimate_and_analysis_are_one_origin_and_cannot_promote():
    evs = [Evidence("statistic", "sensor:sensor.gas_stimato"),
           Evidence("statistic", "sensor:sensor.gas_stimato_cost"),
           Evidence("statistic", "analysis:a1")]
    d = promotion_decision("m", evs, ctx())
    assert not d.promote and "stime" in d.reason


def test_meter_reading_alone_is_enough():
    d = promotion_decision("m", [Evidence("meter_reading", "reading:r1")], ctx())
    assert d.promote and d.reason == "origine primaria forte"


def test_explicit_user_confirmation_alone_is_enough():
    d = promotion_decision("m", [Evidence("user_confirmation", "turn:t3", actor="silvio")], ctx())
    assert d.promote


def test_measured_sensor_plus_person_promote():
    evs = [Evidence("statistic", "sensor:sensor.climatizzatore_energia"), turn("t1", "silvio")]
    assert promotion_decision("m", evs, ctx()).promote


def test_no_self_support_and_no_model_output():
    c = ctx(derived_from={"m": ["d1"], "d1": []},
            memory_sources={"d1": "analysis", "dream1": "dream"},
            memory_evidence={"d1": [turn("t1", "silvio")]})
    d = promotion_decision("m", [Evidence("memory", "memory:d1"), Evidence("memory", "memory:dream1")], c)
    assert not d.promote
    reasons = dict(d.discarded)
    assert reasons["memory:d1"] == "autosostegno" and reasons["memory:dream1"] == "output del modello"


def test_derived_memory_is_never_a_new_origin():
    c = ctx(memory_sources={"d1": "analysis"}, memory_evidence={"d1": [turn("t1", "silvio")]})
    d = promotion_decision("m", [Evidence("memory", "memory:d1"), turn("t2", "silvio")], c)
    assert not d.promote and d.counted_origins == ("actor:silvio",)


def test_derived_from_must_be_acyclic():
    check_acyclic({"a": ["b"], "b": ["c"]})
    with pytest.raises(LineageError):
        check_acyclic({"a": ["b"], "b": ["a"]})
    with pytest.raises(LineageError):
        promotion_decision("m", [], ctx(derived_from={"m": ["m"]}))


def test_quote_validation():
    assert quote_is_supported("si sta bene", "Comunque, in casa si sta bene!")
    assert not quote_is_supported("bene", "in casa si sta bene")          # troppo corta
    assert not quote_is_supported("si sta male", "in casa si sta bene")
    assert validate_turn_evidence(turn("t1", "silvio"), "Ps, comunque in casa si sta bene")
    assert not validate_turn_evidence(turn("t1", "silvio"), None)


def test_statistic_recomputation_tolerance():
    assert statistic_matches(11.5, 11.52)
    assert not statistic_matches(11.5, 10.06)
