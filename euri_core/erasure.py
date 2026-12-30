"""Piano di cancellazione controllata dei dati personali (§4.5 v0.2, passi 1-3).

Il nucleo calcola il piano su una fotografia dei dati fornita dallo store:
chiusura transitiva, rivalutazione delle memorie derivate, riepilogo da far
confermare e riga di ``erasure_log`` senza contenuto. L'esecuzione in una sola
transazione, la pulizia fisica e il ripristino da backup sono dello store (F2).
Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Mapping

from .contracts import Evidence
from .evidence import EvidenceContext, LineageNode, promotion_decision


@dataclass(frozen=True)
class ErasureSelector:
    memory_ids: tuple[str, ...] = ()
    actor: str | None = None
    text: str | None = None                  # sottostringa, senza distinzione di maiuscole
    start: float | None = None
    end: float | None = None

    def is_empty(self) -> bool:
        return not (self.memory_ids or self.actor or self.text or
                    self.start is not None or self.end is not None)


@dataclass(frozen=True)
class TurnView:
    ref: str
    actor: str | None
    text: str
    observed_at: float


@dataclass(frozen=True)
class MemoryView:
    id: str
    content: str
    modality: str
    evidence: tuple[Evidence, ...] = ()
    derived_from: tuple[str, ...] = ()
    source: str = "user"
    created_at: float = 0.0


@dataclass(frozen=True)
class ErasurePlan:
    scope: str
    turn_refs: tuple[str, ...]
    erase_memory_ids: tuple[str, ...]
    downgrade_memory_ids: tuple[str, ...]
    keep_memory_ids: tuple[str, ...]
    evidence_to_delete: tuple[tuple[str, str], ...]     # (memory_id, source_id)
    plan_hash: str = ""
    notes: tuple[str, ...] = field(default_factory=tuple)

    def summary_it(self) -> str:
        """Riepilogo da rileggere all'utente prima della conferma (passo 3)."""
        def n(k, one, many):
            return f"{k} {one if k == 1 else many}"
        parts = [f"cancello {n(len(self.erase_memory_ids), 'ricordo', 'ricordi')} "
                 f"e {n(len(self.turn_refs), 'frase', 'frasi')}"]
        if self.downgrade_memory_ids:
            k = len(self.downgrade_memory_ids)
            parts.append(f"{n(k, 'ricordo scende', 'ricordi scendono')} a 'probabile'")
        return "; ".join(parts)


def _turn_selected(t: TurnView, sel: ErasureSelector) -> bool:
    if sel.memory_ids and not (sel.actor or sel.text or sel.start is not None or sel.end is not None):
        return False
    if sel.actor is not None and t.actor != sel.actor:
        return False
    if sel.text and sel.text.casefold() not in t.text.casefold():
        return False
    if sel.start is not None and t.observed_at < sel.start:
        return False
    if sel.end is not None and t.observed_at > sel.end:
        return False
    return True


def plan_erasure(
    scope: str,
    selector: ErasureSelector,
    turns: Mapping[str, TurnView],
    memories: Mapping[str, MemoryView],
    lineage: Mapping[str, LineageNode],
) -> ErasurePlan:
    """Calcola il piano completo. Non modifica nulla."""
    if selector.is_empty():
        raise ValueError("selettore vuoto: niente da cancellare")

    turn_refs = {ref for ref, t in turns.items() if _turn_selected(t, selector)}
    erase: set[str] = {m for m in selector.memory_ids if m in memories}
    if selector.text:
        needle = selector.text.casefold()
        erase |= {m.id for m in memories.values() if needle in m.content.casefold()}

    removed_sources = {f"turn:{r}" for r in turn_refs}
    downgrade: set[str] = set()
    keep: set[str] = set()
    evidence_to_delete: set[tuple[str, str]] = set()

    # Punto fisso: cancellare o declassare una memoria puo' togliere appoggio ad altre.
    changed = True
    while changed:
        changed = False
        for m in memories.values():
            if m.id in erase:
                continue
            removed_here = {e.source_id for e in m.evidence
                            if e.source_id in removed_sources
                            or (e.kind == "memory" and e.source_id.split(":", 1)[1] in erase)}
            touches_derivation = bool(set(m.derived_from) & erase)
            if not removed_here and not touches_derivation:
                continue
            for src in removed_here:
                evidence_to_delete.add((m.id, src))
            remaining = tuple(e for e in m.evidence if e.source_id not in removed_here)
            if not remaining:
                erase.add(m.id)
                downgrade.discard(m.id)
                keep.discard(m.id)
                changed = True
                continue
            ctx = EvidenceContext(
                lineage=lineage,
                derived_from={k: v.derived_from for k, v in memories.items() if k not in erase},
                memory_sources={k: v.source for k, v in memories.items()},
                memory_evidence={k: v.evidence for k, v in memories.items() if k not in erase},
            )
            still = (m.modality != "asserted") or promotion_decision(m.id, remaining, ctx).promote
            target = keep if still else downgrade
            other = downgrade if still else keep
            if m.id not in target:
                target.add(m.id)
                other.discard(m.id)
                changed = True

    for mid in erase:
        for e in memories[mid].evidence:
            evidence_to_delete.add((mid, e.source_id))

    plan = ErasurePlan(
        scope=scope,
        turn_refs=tuple(sorted(turn_refs)),
        erase_memory_ids=tuple(sorted(erase)),
        downgrade_memory_ids=tuple(sorted(downgrade - erase)),
        keep_memory_ids=tuple(sorted(keep - erase - downgrade)),
        evidence_to_delete=tuple(sorted(evidence_to_delete)),
    )
    return _with_hash(plan)


def _canonical(plan: ErasurePlan) -> str:
    return json.dumps({
        "scope": plan.scope, "turns": plan.turn_refs, "erase": plan.erase_memory_ids,
        "downgrade": plan.downgrade_memory_ids, "keep": plan.keep_memory_ids,
        "evidence": plan.evidence_to_delete,
    }, sort_keys=True, ensure_ascii=False)


def _with_hash(plan: ErasurePlan) -> ErasurePlan:
    digest = hashlib.sha256(_canonical(plan).encode("utf-8")).hexdigest()
    return ErasurePlan(**{**plan.__dict__, "plan_hash": digest})


def verify_plan_hash(plan: ErasurePlan) -> bool:
    """L'autorizzazione e' legata all'hash: un piano alterato non e' piu' quello confermato."""
    return hashlib.sha256(_canonical(plan).encode("utf-8")).hexdigest() == plan.plan_hash


def erasure_log_entry(plan: ErasurePlan, *, authorization_id: str, executed_at: float) -> dict:
    """Riga di ``erasure_log``: solo id, conteggi e hash, mai il contenuto (passo 6)."""
    return {
        "scope": plan.scope,
        "plan_hash": plan.plan_hash,
        "authorization_id": authorization_id,
        "executed_at": float(executed_at),
        "turn_refs": list(plan.turn_refs),
        "erased_memory_ids": list(plan.erase_memory_ids),
        "downgraded_memory_ids": list(plan.downgrade_memory_ids),
        "counts": {
            "turns": len(plan.turn_refs),
            "memories_erased": len(plan.erase_memory_ids),
            "memories_downgraded": len(plan.downgrade_memory_ids),
            "evidence_deleted": len(plan.evidence_to_delete),
        },
    }
