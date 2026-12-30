"""Classi di conoscenza (§10) e piano di cancellazione (§4.5)."""
from __future__ import annotations

import json

import pytest

from euri_core.contracts import Evidence
from euri_core.erasure import (
    ErasureSelector, MemoryView, TurnView, erasure_log_entry, plan_erasure, verify_plan_hash,
)
from euri_core.evidence import LineageNode
from euri_core.knowledge import (
    Conclusion, can_transition, check_report_language, may_repeat_experiment, render,
    validate_conclusion,
)

# ------------------------------------------------------------------ conoscenza

CORR = Conclusion("c1", "correlation", "nei giorni col clima acceso il gas è stato più basso",
                  n=4, period=(0.0, 1.0), effect=-3.4, confounders=("outdoor_temperature",))
EXP_OK = Conclusion("e1", "experimental_result", "con il clima acceso il gas scende di 2,8 m³/g",
                    n=8, effect=-2.8, effect_interval=(-3.4, -2.2), controls=("outdoor_temperature",),
                    design="alternating", outcome="supported", test_kind="alternating_days")


def test_requirements_per_class():
    assert validate_conclusion(CORR) == []
    assert "vanno dichiarate le variabili confondenti" in validate_conclusion(
        Conclusion("c", "correlation", "x", n=4, period=(0, 1), effect=1.0))
    assert validate_conclusion(Conclusion("o", "observation", "ieri 8,5 m³")) != []
    assert validate_conclusion(EXP_OK) == []
    weak = Conclusion("e", "experimental_result", "x", n=2, effect=1.0, effect_interval=(0, 2),
                      design="alternating", outcome="supported", test_kind="alternating_days")
    problems = validate_conclusion(weak)
    assert any("temperatura esterna" in p for p in problems) and any("almeno" in p for p in problems)


def test_correlation_never_becomes_causal_alone():
    assert can_transition("correlation", "causal_hypothesis")
    assert not can_transition("correlation", "experimental_result")
    assert not can_transition("causal_hypothesis", "experimental_result")
    assert can_transition("causal_hypothesis", "experimental_result", has_experiment=True)
    assert not may_repeat_experiment(2) and may_repeat_experiment(1)


def test_causal_words_require_successful_experiment():
    text = "Il clima fa risparmiare circa 1 € al giorno"
    assert check_report_language(text, [CORR])
    assert check_report_language(text, [EXP_OK]) == []
    failed = Conclusion(**{**EXP_OK.__dict__, "outcome": "inconclusive"})
    assert check_report_language("Verificato: il clima riduce il gas", [failed])
    assert check_report_language("Nei giorni col clima il gas è stato più basso", [CORR]) == []


def test_rendering_by_class():
    assert render(CORR).endswith("(associazione, non causa)")
    assert render(EXP_OK).startswith("Verificato:")
    assert render(Conclusion(**{**EXP_OK.__dict__, "outcome": "inconclusive"})).startswith("Esperimento non concluso")


# --------------------------------------------------------------- cancellazione

LINEAGE = {f"turn:{r}": LineageNode(f"turn:{r}", None, True) for r in ("t1", "t2", "t3", "t4")}
TURNS = {
    "t1": TurnView("t1", "renata", "torno da scuola alle 14", 100.0),
    "t2": TurnView("t2", "renata", "il martedì ho piscina", 200.0),
    "t3": TurnView("t3", "silvio", "Renata il martedì ha piscina", 300.0),
    "t4": TurnView("t4", "flora", "in camera fa troppo caldo", 400.0),
}


def ev(ref, actor):
    return Evidence("turn", f"turn:{ref}", actor=actor, quote="x" * 8)


MEMS = {
    "orari": MemoryView("orari", "Renata torna alle 14", "probable", (ev("t1", "renata"),)),
    "piscina": MemoryView("piscina", "Renata ha piscina il martedì", "asserted",
                          (ev("t2", "renata"), ev("t3", "silvio"))),
    "camera": MemoryView("camera", "In camera fa caldo", "probable", (ev("t4", "flora"),)),
    "sintesi": MemoryView("sintesi", "Il martedì pomeriggio Renata è fuori", "probable",
                          (Evidence("memory", "memory:piscina"),), derived_from=("piscina",),
                          source="analysis"),
}


def test_erase_person_plans_closure_and_downgrade():
    plan = plan_erasure("home", ErasureSelector(actor="renata"), TURNS, MEMS, LINEAGE)
    assert plan.turn_refs == ("t1", "t2")
    assert plan.erase_memory_ids == ("orari",)
    assert plan.downgrade_memory_ids == ("piscina",)       # resta solo la parola di Silvio
    assert "camera" not in plan.erase_memory_ids + plan.downgrade_memory_ids
    assert ("piscina", "turn:t2") in plan.evidence_to_delete
    assert plan.summary_it() == "cancello 1 ricordo e 2 frasi; 1 ricordo scende a 'probabile'"


def test_erasing_a_memory_cascades_to_derived():
    plan = plan_erasure("home", ErasureSelector(memory_ids=("piscina",)), TURNS, MEMS, LINEAGE)
    assert plan.turn_refs == ()
    assert set(plan.erase_memory_ids) == {"piscina", "sintesi"}


def test_plan_hash_binds_authorization_and_log_has_no_content():
    plan = plan_erasure("home", ErasureSelector(actor="renata"), TURNS, MEMS, LINEAGE)
    assert verify_plan_hash(plan)
    tampered = type(plan)(**{**plan.__dict__, "erase_memory_ids": ("orari", "camera")})
    assert not verify_plan_hash(tampered)
    entry = json.dumps(erasure_log_entry(plan, authorization_id="auth1", executed_at=1.0))
    for text in ["scuola", "piscina il", "Renata torna", "martedì"]:
        assert text not in entry


def test_empty_selector_is_refused():
    with pytest.raises(ValueError):
        plan_erasure("home", ErasureSelector(), TURNS, MEMS, LINEAGE)
