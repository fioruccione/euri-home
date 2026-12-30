"""Ranking epistemico e recall temporale delle memorie.

Derivato da Euri ``core/memory_risk.py`` e ``core/temporal_recall.py``
(commit f59ad17), Apache-2.0. Modifiche per Euri Home:
- ``config`` (nomi di proprietario e assistente) sostituito dal profilo ``Policy``;
- tabella del rischio per fonte presa dal profilo (§3.3 della v0.2);
- fonti "vissute" e "derivate" del recall temporale prese dal profilo.
La logica di calcolo e di ordinamento e' invariata.
"""
from __future__ import annotations

from .policy import DEFAULT_POLICY, Policy

_CONSOLIDATION_RISK_RANK = {"ok": 0, "watch": 25, "high": 80}


def _audit_flag(doc: dict) -> int:
    try:
        return int(doc.get("audit_flag") or 0)
    except (TypeError, ValueError):
        return 0


def memory_risk_rank(doc: dict) -> int:
    """0 = nessun rischio noto, valori alti = demuovere. Ordinamento, non filtro."""
    if not doc:
        return 0
    risk = 0
    if doc.get("safety_flag"):
        risk += 100
    if doc.get("correction_pending"):
        risk += 90
    if doc.get("provenance_stale"):
        risk += 80
    cr = doc.get("consolidation_risk") or {}
    if isinstance(cr, dict):
        risk += _CONSOLIDATION_RISK_RANK.get(str(cr.get("level") or "ok").lower(), 0)
    audit = _audit_flag(doc)
    if audit > 0:
        risk += min(90, 45 + audit * 10)
    if doc.get("requires_verification"):
        risk += 30
    axes = doc.get("memory_axes") or {}
    if isinstance(axes, dict) and axes.get("subject_status") == "acephalous":
        risk += 30
    return risk


def memory_epistemic_rank(doc: dict, *, policy: Policy = DEFAULT_POLICY) -> int:
    """Rischio complessivo: flag del nodo piu' affidabilita' della fonte."""
    source = str((doc or {}).get("source") or "").lower()
    return memory_risk_rank(doc) + policy.source_risk_rank.get(source, policy.source_risk_default)


def is_document_summary(doc: dict) -> bool:
    """Riconosce sintesi documentali (nuove e legacy)."""
    if not doc:
        return False
    if str(doc.get("memory_kind") or "").lower() == "document_summary":
        return True
    tags = doc.get("tags") or []
    if not isinstance(tags, (list, tuple, set)) or "clipboard" not in tags:
        return False
    if str(doc.get("source") or "").lower() != "teach":
        return False
    content = str(doc.get("content") or "").lstrip().lower()
    return content.startswith((
        "testo analizzato dagli appunti:",
        "immagine analizzata dagli appunti:",
    ))


def rank_memories_epistemically(
    results: list[dict],
    limit: int | None = None,
    *,
    policy: Policy = DEFAULT_POLICY,
) -> list[dict]:
    """Riordina un pool gia' ordinato per pertinenza senza distruggerne il segnale.

    Ogni 25 punti di rischio valgono circa una posizione. Sort stabile. I nodi
    superati o in quarantena non sono evidenza utilizzabile.
    """
    if not results:
        return []
    ranked: list[tuple[float, int, int, dict]] = []
    for position, doc in enumerate(results):
        if doc.get("superseded_by") or doc.get("correction_pending"):
            continue
        risk = memory_epistemic_rank(doc, policy=policy)
        ranked.append((position + risk / 25.0, risk, position, doc))
    ranked.sort(key=lambda item: item[:3])
    ordered = [item[3] for item in ranked]
    return ordered if limit is None else ordered[:limit]


def memory_verification_suffix(doc: dict, *, policy: Policy = DEFAULT_POLICY) -> str:
    """Nota compatta da appendere al testo iniettato nel contesto del modello."""
    if not doc:
        return ""
    is_interpretation = (
        doc.get("memory_kind") == "reflection" or doc.get("source") == "reflection"
    )
    is_document = is_document_summary(doc)
    reasons: list[str] = []
    if doc.get("correction_pending"):
        reasons.append("contestato nel contesto, correzione in sospeso")
    if doc.get("provenance_stale"):
        reasons.append("provenienza fragile")
    if doc.get("passive_support") == "tacit_acceptance":
        reasons.append(
            f"vecchio assenso tacito, non conferma di {policy.owner_display_name}"
        )
    cr = doc.get("consolidation_risk") or {}
    if isinstance(cr, dict):
        level = str(cr.get("level") or "ok").lower()
        if level in {"watch", "high"}:
            reasons.append(f"rischio {level}")
    if _audit_flag(doc) > 0:
        reasons.append("contestato")
    axes = doc.get("memory_axes") or {}
    if isinstance(axes, dict) and axes.get("subject_status") == "acephalous":
        reasons.append("soggetto incerto")
    if doc.get("requires_verification") and not reasons:
        reasons.append("da verificare")
    if is_interpretation:
        assistant_label = policy.assistant_display_name.upper()
        if reasons:
            return (
                f" [INTERPRETAZIONE DI {assistant_label}, non fatto confermato; "
                f"DA VERIFICARE: {', '.join(dict.fromkeys(reasons))}]"
            )
        return f" [INTERPRETAZIONE DI {assistant_label}, non fatto confermato]"
    if is_document:
        owner = policy.owner_display_name
        if reasons:
            return (
                f" [SINTESI DI DOCUMENTO FORNITO DA {owner}, non verifica interna; "
                f"DA VERIFICARE: {', '.join(dict.fromkeys(reasons))}]"
            )
        return f" [SINTESI DI DOCUMENTO FORNITO DA {owner}, non verifica interna]"
    if not reasons:
        return ""
    return f" [DATO DA VERIFICARE: {', '.join(dict.fromkeys(reasons))}]"


# ------------------------------------------------------------------ recall temporale

def _timestamp(value) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def memory_event_interval(memory: dict) -> tuple[float, float] | None:
    """Tempo dell'evento, con fallback all'affermazione e poi al salvataggio."""
    temporal = memory.get("temporal_context") or {}
    start = _timestamp(memory.get("event_start"))
    if start is None:
        start = _timestamp(temporal.get("event_start"))
    end = _timestamp(memory.get("event_end"))
    if end is None:
        end = _timestamp(temporal.get("event_end"))
    if start is not None:
        return start, end if end is not None else start
    asserted = _timestamp(memory.get("asserted_at"))
    if asserted is None:
        asserted = _timestamp(temporal.get("asserted_at"))
    created = _timestamp(memory.get("created_at"))
    anchor = asserted if asserted is not None else created
    return (anchor, anchor) if anchor is not None else None


def memory_occurs_in_window(memory: dict, ts_start: float, ts_end: float) -> bool:
    interval = memory_event_interval(memory)
    if interval is None:
        return False
    start, end = interval
    return start <= ts_end and end >= ts_start


def _recent_sort_key(memory: dict) -> float:
    interval = memory_event_interval(memory)
    return interval[1] if interval is not None else float("-inf")


def _split_by_source(usable: list[dict], policy: Policy):
    conv = [m for m in usable if m.get("source") in policy.conversational_sources]
    derived = [m for m in usable if m.get("source") in policy.derived_sources]
    other = [m for m in usable
             if m.get("source") not in policy.conversational_sources
             and m.get("source") not in policy.derived_sources]
    return conv, derived, other


def prioritize_window(window_mems: list[dict], max_conv: int = 8,
                      max_derived: int = 6, max_other: int = 2, *,
                      policy: Policy = DEFAULT_POLICY) -> list[dict]:
    """Diario vissuto in testa, consolidazioni poi, interpretazioni in coda e limitate."""
    usable = rank_memories_epistemically(window_mems, policy=policy)
    conv, derived, other = _split_by_source(usable, policy)
    return conv[:max_conv] + derived[:max_derived] + other[:max_other]


def prioritize_recent_window(
    window_mems: list[dict],
    ts_start: float,
    ts_end: float,
    *,
    max_conv: int = 8,
    max_derived: int = 6,
    max_other: int = 2,
    policy: Policy = DEFAULT_POLICY,
) -> list[dict]:
    """Diario recente fail-closed: filtra sul tempo effettivo dell'evento."""
    usable = [
        m for m in rank_memories_epistemically(window_mems, policy=policy)
        if memory_occurs_in_window(m, ts_start, ts_end)
    ]
    conv, derived, other = _split_by_source(usable, policy)
    key = _recent_sort_key
    return (sorted(conv, key=key, reverse=True)[:max_conv]
            + sorted(derived, key=key, reverse=True)[:max_derived]
            + sorted(other, key=key, reverse=True)[:max_other])
