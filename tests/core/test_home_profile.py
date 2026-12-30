"""Comportamento del profilo HOME (le differenze volute rispetto a Euri)."""
from __future__ import annotations

import datetime as dt

import pytest

from euri_core import epistemic, scope
from euri_core.lang_it import time_parser
from euri_core.policy import EURI_COMPAT, HOME
from euri_core.ports import FixedNowClock, FrozenClock
from euri_core.schema_projection import build_schema_projection_from_documents, new_generation_id


# ------------------------------------------------------------------------ scope

def test_home_scope_values():
    assert scope.normalize_scope(None) == "home"
    assert scope.normalize_scope("home") == "home"
    assert scope.experiment_scope("Prova clima più caldo") == "home:experiment_prova_clima_piu_caldo"
    assert scope.normalize_scope("home:experiment_prova") == "home:experiment_prova"
    # valori di Euri o corrotti non vengono "ripuliti" nel profilo casa
    assert scope.normalize_scope("personal") == scope.INVALID_SCOPE
    assert scope.normalize_scope("experiment_prova") == scope.INVALID_SCOPE
    assert scope.normalize_scope("home:experiment_" + "a" * 65) == scope.INVALID_SCOPE
    assert scope.normalize_scope("personal", policy=EURI_COMPAT) == "personal"


def test_scope_type_validates_and_names_file():
    assert scope.home_scope().file_stem == "home"
    exp = scope.Scope("home:experiment_prova")
    assert exp.is_experiment and exp.file_stem == "home_experiment_prova"
    for bad in ["HOME", " home", "personal", "home:experiment_", "home;drop", "", None]:
        with pytest.raises(scope.ScopeViolation):
            scope.Scope(bad)


def test_require_same_scope():
    scope.require_same_scope(scope.home_scope(), scope.Scope("home"))
    with pytest.raises(scope.ScopeViolation):
        scope.require_same_scope(scope.home_scope(), scope.Scope("home:experiment_x"))
    with pytest.raises(scope.ScopeViolation):
        scope.require_same_scope(scope.home_scope(), "home")


def test_derive_scope_fails_closed_across_scopes():
    docs = [{"memory_scope": "home"}, {"memory_scope": "home:experiment_x"}]
    assert scope.derive_scope(docs) is None
    assert scope.derive_scope([{"memory_scope": "home"}, {}]) == "home"


# --------------------------------------------------------------- ranking §3.3

@pytest.mark.parametrize("source,rank", [
    ("meter_reading", 0), ("user", 0), ("teach", 0), ("statistic", 5), ("ha_event", 5),
    ("analysis", 10), ("conversation", 10), ("passive", 10), ("dream", 25), ("reflection", 25),
    ("sconosciuta", 15),
])
def test_home_source_ranks(source, rank):
    assert epistemic.memory_epistemic_rank({"source": source}) == rank


def test_meter_reading_beats_estimate_in_ranking():
    pool = [{"id": "stima", "source": "analysis"}, {"id": "lettura", "source": "meter_reading"},
            {"id": "sogno", "source": "dream"}]
    ordered = [d["id"] for d in epistemic.rank_memories_epistemically(pool)]
    assert ordered.index("lettura") < ordered.index("sogno")


def test_compat_profile_keeps_euri_conversation_rank():
    assert epistemic.memory_epistemic_rank({"source": "conversation"}, policy=EURI_COMPAT) == 5
    assert epistemic.memory_epistemic_rank({"source": "conversation"}) == 10


# ----------------------------------------------------------- orologio iniettato

def test_time_parser_uses_injected_clock():
    fixed = dt.datetime(2026, 12, 15, 10, 0, tzinfo=time_parser.ROME)
    due = time_parser.extract_due_date("domani alle 7:30", clock=FixedNowClock(fixed))
    assert due.isoformat() == "2026-12-16T07:30:00+01:00"
    assert time_parser.extract_due_date("accendi il clima in sala", clock=FixedNowClock(fixed)) is None


def test_schema_projection_is_deterministic_with_frozen_clock():
    docs = [{"id": f"m{i}", "content": f"Il Daikin della sala consuma {i} kWh",
             "source": "user", "memory_scope": "home"} for i in range(3)]
    a = build_schema_projection_from_documents(docs, generation="g", clock=FrozenClock(1.0))
    b = build_schema_projection_from_documents(docs, generation="g", clock=FrozenClock(1.0))
    assert a == b and a["scope"] == "home" and a["created_at"] == pytest.approx(1.001)
    assert new_generation_id(clock=FrozenClock(1.0, step=0.5)) == "1500-f0000000"
