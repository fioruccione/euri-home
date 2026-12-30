"""Corrispondenza tra le funzioni di Euri registrate in F0 e quelle di Euri Core.

Ogni funzione presente nei golden deve comparire in ``MAPPED`` oppure in
``EXCLUDED`` con un motivo: il test fallisce se ne compare una non classificata.
Licenza: Apache-2.0.
"""
from __future__ import annotations

# nome in Euri -> (nome in Euri Core, passa policy=EURI_COMPAT, passa clock)
MAPPED: dict[str, tuple[str, bool, bool]] = {}


def _m(prefix_src: str, prefix_dst: str, names: str, *, policy=(), clock=()):
    for n in names.split():
        MAPPED[f"{prefix_src}.{n}"] = (f"{prefix_dst}.{n}", n in policy, n in clock)


_m("core.memory_scope", "euri_core.scope",
   "normalize_scope experiment_scope scope_of is_experimental current_scope "
   "derive_scope parse_scope_command",
   policy={"normalize_scope", "experiment_scope", "scope_of", "is_experimental",
           "current_scope", "derive_scope"})
_m("core.memory_guard", "euri_core.guard", "scan_content evaluate is_untrusted",
   policy={"evaluate", "is_untrusted"})
_m("core.memory_axes", "euri_core.axes", "_clean _entities _subject_status analyze_memory_axes")
_m("core.memory_risk", "euri_core.epistemic",
   "_audit_flag is_document_summary memory_epistemic_rank memory_risk_rank "
   "memory_verification_suffix rank_memories_epistemically",
   policy={"memory_epistemic_rank", "memory_verification_suffix",
           "rank_memories_epistemically"})
_m("core.temporal_recall", "euri_core.epistemic", "prioritize_window",
   policy={"prioritize_window"})
_m("core.honesty", "euri_core.honesty", "scrub_unbacked_save_claim")
_m("core.intent_router", "euri_core.lang_it.intent_router", "classify detect_note_category")
_m("core.time_parser", "euri_core.lang_it.time_parser",
   "_digitize_relative_words extract_due_date resolve_relative_date",
   clock={"extract_due_date", "resolve_relative_date"})
_m("utils.date_utils", "euri_core.lang_it.time_parser",
   "_normalize_italian_time format_datetime format_datetime_full from_timestamp "
   "to_timestamp parse_italian_date",
   clock={"parse_italian_date"})
_m("core.action_controller", "euri_core.action_policy",
   "_extract_json _grounding_tokens _prompt agenda_target_is_grounded "
   "build_capability_snapshot has_explicit_agenda_authority looks_actionable")
_m("core.memory_schema", "euri_core.schema_projection",
   "_ambient_entities _diverse_member_ids _label_is_explicit_in_query _member_priority "
   "_normalise_label _query_tokens _retrieval_policy _supported_entity_label "
   "schema_memory_rejection_reason build_schema_projection_from_documents",
   policy={"_ambient_entities", "_diverse_member_ids", "_member_priority",
           "schema_memory_rejection_reason", "build_schema_projection_from_documents"},
   clock={"build_schema_projection_from_documents"})
_m("core.personality_model", "euri_core.evidence",
   "_normalized_quote _clean_model_text _parse_json_object _evidence_from_proposal "
   "_merge_evidence _support_metrics",
   policy={"_evidence_from_proposal"})


_REDIS = "accesso a Redis: sostituito dallo store SQLite (F2)"
_PERSONALITY = ("modello di personalita' escluso (§1 v0.2): si conserva solo la "
                "validazione delle evidenze")
_SEMANTIC = ("semantic_turn: si estraggono solo i contratti (§2 v0.2), non il "
             "servizio di interpretazione del turno")

EXCLUDED: dict[str, str] = {
    "core.memory_scope.redis_tag_value": _REDIS,
    "core.memory_scope.scope_clause": _REDIS,
    "core.memory_scope._decode": _REDIS,
    "core.memory_schema.load_current_schema_projection":
        _REDIS + "; la verifica di versione e' in validate_projection",
    "core.personality_model._decode": _REDIS,
    "core.personality_model.empty_projection": _PERSONALITY,
    "core.personality_model.validate_proposals": _PERSONALITY,
    "core.personality_model.evolve_projection": _PERSONALITY,
    "core.personality_model.render_projection": _PERSONALITY,
    "core.personality_model._refresh_trait_state": _PERSONALITY,
}


def classify(function: str) -> str:
    if function in MAPPED:
        return "mapped"
    if function in EXCLUDED:
        return "excluded"
    if function.startswith("core.semantic_turn."):
        return "excluded"
    return "unclassified"


def exclusion_reason(function: str) -> str:
    if function.startswith("core.semantic_turn."):
        return _SEMANTIC
    return EXCLUDED[function]
