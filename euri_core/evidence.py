"""Validazione delle evidenze e regole di indipendenza (§3.4 della v0.2).

Parte 1 - derivata da Euri ``core/personality_model.py`` (commit f59ad17),
Apache-2.0: normalizzazione delle citazioni, accettazione delle sole citazioni
contigue di turni autenticati, fusione delle evidenze e metriche di supporto.
Modifiche: radice dello scope dal profilo; nessun accesso a Redis.

Parte 2 - codice nuovo di Euri Home: origini, catena ``source_lineage``,
aciclicita' di ``derived_from`` e regole di promozione da ``probable`` ad
``asserted``. Il modello non dichiara mai un'origine: la risolve il codice.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Iterable, Mapping

from .contracts import MODEL_OUTPUT_SOURCES, Evidence
from .policy import DEFAULT_POLICY, Policy
from .scope import normalize_scope

MIN_QUOTE_CHARS = 8

# =================================================================== parte 1 (Euri)


def _normalized_quote(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", str(text or "").casefold(), flags=re.UNICODE))


def _clean_model_text(text: str) -> str:
    if not text:
        return ""
    if "<channel|>" in text:
        text = text.split("<channel|>", 1)[-1]
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    return text.strip()


def _parse_json_object(raw: str) -> dict | None:
    cleaned = _clean_model_text(raw)
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(cleaned[start:end + 1])
    except (TypeError, ValueError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def quote_is_supported(quote: str, verbatim: str) -> bool:
    """La citazione normalizzata e' contenuta nel testo verbatim (min. 8 caratteri)."""
    quote_norm = _normalized_quote(quote)
    return len(quote_norm) >= MIN_QUOTE_CHARS and quote_norm in _normalized_quote(verbatim)


def _evidence_from_proposal(
    proposal: dict,
    turns_by_ref: dict[str, dict],
    *,
    new_owner_refs: frozenset[str],
    policy: Policy = DEFAULT_POLICY,
) -> list[dict]:
    """Accetta soltanto citazioni contigue di turni utente autenticati.

    Almeno una fonte deve essere nuova rispetto al checkpoint: il modello non puo'
    mantenere vivo un contenuto ricitando per sempre lo stesso vecchio turno.
    """
    raw_items = proposal.get("evidence")
    if not isinstance(raw_items, list):
        return []
    accepted: list[dict] = []
    seen: set[str] = set()
    for item in raw_items[:6]:
        if not isinstance(item, dict):
            continue
        ref = str(item.get("turn_ref") or "").strip()
        quote = str(item.get("quote") or "").strip()
        turn = turns_by_ref.get(ref)
        if (
            not ref
            or ref in seen
            or turn is None
            or turn.get("role") != "user"
            or not turn.get("trusted")
            or normalize_scope(turn.get("memory_scope"), policy=policy) != policy.root_scope
        ):
            continue
        if not quote_is_supported(quote, turn.get("content") or ""):
            continue
        seen.add(ref)
        accepted.append({
            "turn_ref": ref,
            "quote": quote[:500],
            "conversation_id": str(turn.get("conversation_id") or ""),
            "segment_id": turn.get("segment_id"),
            "observed_at": float(turn.get("observed_at") or 0.0),
        })
    if not any(item["turn_ref"] in new_owner_refs for item in accepted):
        return []
    return accepted


def _merge_evidence(current: list[dict], incoming: list[dict]) -> list[dict]:
    by_ref = {
        str(item.get("turn_ref") or ""): dict(item)
        for item in current
        if isinstance(item, dict) and item.get("turn_ref")
    }
    for item in incoming:
        by_ref.setdefault(str(item["turn_ref"]), dict(item))
    return sorted(
        by_ref.values(),
        key=lambda item: (float(item.get("observed_at") or 0), item.get("turn_ref", "")),
    )[-20:]


def _support_metrics(trait: dict) -> tuple[int, int]:
    support = list(trait.get("support") or [])
    refs = {str(item.get("turn_ref") or "") for item in support if item.get("turn_ref")}
    contexts = {
        (str(item.get("conversation_id") or ""), item.get("segment_id"))
        for item in support
        if item.get("conversation_id")
    }
    return len(refs), len(contexts)


# ============================================================ parte 2 (Euri Home)


class LineageError(ValueError):
    """Catena di provenienza non valida (ciclo, nodo mancante, autosostegno)."""


@dataclass(frozen=True)
class LineageNode:
    """Una riga di ``source_lineage``."""

    source_id: str
    parent_id: str | None
    is_primary: bool
    is_estimate: bool = False


def resolve_origin(source_id: str, lineage: Mapping[str, LineageNode]) -> LineageNode:
    """Risale ``parent_id`` fino all'origine. Un ciclo o un nodo mancante falliscono chiusi."""
    seen: set[str] = set()
    current = source_id
    estimate = False
    while True:
        if current in seen:
            raise LineageError(f"ciclo nella catena di provenienza: {source_id}")
        seen.add(current)
        node = lineage.get(current)
        if node is None:
            raise LineageError(f"sorgente sconosciuta: {current}")
        estimate = estimate or node.is_estimate
        if node.parent_id is None:
            # Una stima resta una stima anche se il suo genitore e' una misura fisica.
            return LineageNode(node.source_id, None, node.is_primary, estimate)
        current = node.parent_id


def check_acyclic(edges: Mapping[str, Iterable[str]]) -> None:
    """Verifica che il grafo ``derived_from`` (memoria -> memorie origine) sia aciclico."""
    WHITE, GREY, BLACK = 0, 1, 2
    colour: dict[str, int] = {}

    def visit(node: str, path: list[str]):
        colour[node] = GREY
        for nxt in edges.get(node, ()):
            state = colour.get(nxt, WHITE)
            if state == GREY:
                raise LineageError("ciclo in derived_from: " + " -> ".join(path + [node, nxt]))
            if state == WHITE:
                visit(nxt, path + [node])
        colour[node] = BLACK

    for start in list(edges):
        if colour.get(start, WHITE) == WHITE:
            visit(start, [])


def memory_closure(memory_id: str, derived_from: Mapping[str, Iterable[str]]) -> set[str]:
    """Tutte le memorie da cui ``memory_id`` discende, lei compresa."""
    out: set[str] = set()
    stack = [memory_id]
    while stack:
        node = stack.pop()
        if node in out:
            continue
        out.add(node)
        stack.extend(derived_from.get(node, ()))
    return out


@dataclass(frozen=True)
class PromotionDecision:
    promote: bool
    counted_origins: tuple[str, ...]
    discarded: tuple[tuple[str, str], ...] = ()     # (source_id, motivo)
    reason: str = ""


@dataclass
class EvidenceContext:
    """Cio' che serve per decidere: provenienza delle sorgenti e grafo delle memorie."""

    lineage: Mapping[str, LineageNode]
    derived_from: Mapping[str, Iterable[str]] = field(default_factory=dict)
    memory_sources: Mapping[str, str] = field(default_factory=dict)   # memory_id -> source
    memory_evidence: Mapping[str, Iterable[Evidence]] = field(default_factory=dict)


def _memory_origins(memory_id: str, ctx: EvidenceContext, visiting: frozenset[str]) -> list[tuple[Evidence, LineageNode | None, str | None]]:
    """Una memoria derivata non e' mai un'origine nuova: si espande nelle origini delle sue evidenze."""
    if memory_id in visiting:
        raise LineageError(f"autosostegno attraverso la memoria {memory_id}")
    if ctx.memory_sources.get(memory_id) in MODEL_OUTPUT_SOURCES:
        return [(Evidence("memory", f"memory:{memory_id}"), None, "output del modello")]
    out = []
    for ev in ctx.memory_evidence.get(memory_id, ()):
        out.extend(_origins_of(ev, ctx, visiting | {memory_id}))
    return out


def _origins_of(ev: Evidence, ctx: EvidenceContext, visiting: frozenset[str]):
    if ev.kind == "memory":
        return _memory_origins(ev.source_id.split(":", 1)[1], ctx, visiting)
    try:
        node = resolve_origin(ev.source_id, ctx.lineage)
    except LineageError as exc:
        return [(ev, None, str(exc))]
    return [(ev, node, None)]


def _origin_key(ev: Evidence, node: LineageNode) -> str:
    """Regola 2: la stessa persona conta una volta sola, qualunque turno citi."""
    if ev.kind in {"turn", "user_confirmation"} and ev.actor:
        return f"actor:{ev.actor}"
    return node.source_id


def promotion_decision(
    memory_id: str,
    evidences: Iterable[Evidence],
    ctx: EvidenceContext,
) -> PromotionDecision:
    """Decide se una memoria ``probable`` puo' diventare ``asserted`` (§3.4)."""
    check_acyclic(ctx.derived_from)
    own_closure = memory_closure(memory_id, ctx.derived_from)
    counted: dict[str, str] = {}
    estimates: set[str] = set()
    discarded: list[tuple[str, str]] = []
    strong = False

    for ev in evidences:
        if ev.kind == "memory" and ev.source_id.split(":", 1)[1] in own_closure:
            discarded.append((ev.source_id, "autosostegno"))
            continue
        try:
            resolved = _origins_of(ev, ctx, frozenset({memory_id}))
        except LineageError as exc:
            discarded.append((ev.source_id, str(exc)))
            continue
        for leaf, node, problem in resolved:
            if problem:
                discarded.append((leaf.source_id, problem))
                continue
            if not node.is_primary:
                discarded.append((leaf.source_id, "origine non primaria"))
                continue
            key = _origin_key(leaf, node)
            if node.is_estimate:
                estimates.add(key)            # regola 4: sostiene, non promuove
                continue
            counted.setdefault(key, leaf.source_id)
            if leaf.kind in {"meter_reading", "user_confirmation"}:
                strong = True                 # regola 5

    origins = tuple(sorted(counted))
    if strong:
        return PromotionDecision(True, origins, tuple(discarded), "origine primaria forte")
    if len(counted) >= 2:
        return PromotionDecision(True, origins, tuple(discarded), "due origini primarie distinte")
    reason = "una sola origine primaria" if counted else "nessuna origine primaria"
    if estimates and not counted:
        reason = "solo stime: sostengono 'probable' ma non promuovono"
    return PromotionDecision(False, origins, tuple(discarded), reason)


def validate_turn_evidence(ev: Evidence, turn_text: str | None) -> bool:
    """Evidenza di tipo turno: la citazione deve stare nel verbatim (§3.4, tabella)."""
    return ev.kind == "turn" and bool(turn_text) and quote_is_supported(ev.quote or "", turn_text)


def statistic_matches(declared: float, recomputed: float, *, rel_tol: float = 0.02,
                      abs_tol: float = 0.01) -> bool:
    """Evidenza statistica: il valore dichiarato coincide con quello ricalcolato."""
    return abs(declared - recomputed) <= max(abs_tol, rel_tol * abs(recomputed))
