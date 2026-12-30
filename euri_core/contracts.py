"""Contratti dati di Euri Core (§3.1, §3.2, §3.4, §10 della v0.2).

Gli insiemi ammessi di modalita', durata ed effetti sono estratti da Euri
``core/semantic_turn.py`` (commit f59ad17), Apache-2.0: solo le costanti, non il
servizio di interpretazione del turno. Il resto e' codice nuovo di Euri Home.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from .scope import Scope

# ------------------------------------------- costanti estratte da semantic_turn.py

SEMANTIC_FRAME_VERSION = 7
FACT_MODALITIES = frozenset({
    "asserted", "probable", "planned", "pending", "counterfactual", "unspecified",
})
FACT_DURABILITY = frozenset({"reusable", "session_only", "unspecified"})
MEMORY_DISPOSITIONS = frozenset({"candidate", "ephemeral", "no_store", "unspecified"})
ACTION_EFFECT_SCOPES = frozenset({
    "response", "read", "write", "state_change", "external", "unspecified",
})
OPERATIONAL_ACTION_EFFECT_SCOPES = frozenset({"read", "write", "state_change", "external"})
ACTION_POLARITIES = frozenset({"requested", "negated", "hypothetical", "unspecified"})
EVIDENCE_DEPENDENCIES = frozenset({"none", "optional", "required"})

Modality = Literal["asserted", "probable", "planned", "pending", "counterfactual", "unspecified"]
Durability = Literal["reusable", "session_only", "unspecified"]

# ------------------------------------------------------------------ fonti (§3.2)

SOURCES = frozenset({
    "user", "teach", "conversation", "passive", "ha_event", "statistic",
    "meter_reading", "analysis", "dream", "reflection",
})
#: Fonti che sono output del modello: non possono mai sostenere una memoria (§3.4 r.3).
MODEL_OUTPUT_SOURCES = frozenset({"dream", "reflection"})

MemoryStatus = Literal["active", "superseded", "quarantined", "expired", "erased"]
KnowledgeClass = Literal["observation", "correlation", "causal_hypothesis", "experimental_result"]
KNOWLEDGE_CLASSES = ("observation", "correlation", "causal_hypothesis", "experimental_result")


@dataclass(frozen=True)
class Provenance:
    source: str
    actor: str | None = None
    turn_ref: str | None = None
    ha_context_id: str | None = None
    derived_from: tuple[str, ...] = ()

    def __post_init__(self):
        if self.source not in SOURCES:
            raise ValueError(f"fonte sconosciuta: {self.source!r}")


@dataclass(frozen=True)
class Fact:
    text: str
    modality: Modality = "unspecified"
    durability: Durability = "unspecified"

    def __post_init__(self):
        if self.modality not in FACT_MODALITIES:
            raise ValueError(f"modalita' non ammessa: {self.modality!r}")
        if self.durability not in FACT_DURABILITY:
            raise ValueError(f"durata non ammessa: {self.durability!r}")


EvidenceKind = Literal["turn", "ha_event", "statistic", "meter_reading", "user_confirmation", "memory"]
EVIDENCE_KINDS = frozenset({"turn", "ha_event", "statistic", "meter_reading",
                            "user_confirmation", "memory"})


@dataclass(frozen=True)
class Evidence:
    """Un appoggio per una memoria. ``source_id`` e' risolto dal codice, mai dal modello.

    Esempi di ``source_id``: ``turn:<turn_ref>``, ``reading:<id>``,
    ``sensor:sensor.gas_stimato``, ``memory:<id>``.
    """

    kind: EvidenceKind
    source_id: str
    actor: str | None = None          # chi ha parlato (solo turni e conferme)
    quote: str | None = None          # citazione verbatim (solo turni)
    value: float | None = None        # valore dichiarato (statistiche, letture)
    observed_at: float = 0.0

    def __post_init__(self):
        if self.kind not in EVIDENCE_KINDS:
            raise ValueError(f"tipo di evidenza sconosciuto: {self.kind!r}")
        if ":" not in self.source_id:
            raise ValueError("source_id deve avere la forma '<tipo>:<id>'")


@dataclass(frozen=True)
class MemoryRecord:
    id: str
    scope: Scope
    content: str
    provenance: Provenance
    modality: Modality = "probable"
    durability: Durability = "reusable"
    knowledge_class: KnowledgeClass = "observation"
    status: MemoryStatus = "active"
    created_at: float = 0.0
    requires_verification: bool = False
    expires_at: float | None = None      # TTL (§4.1): poi "expired" dal job di pulizia
    evidence: tuple[Evidence, ...] = ()
    flags: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Turn:
    """Turno verbatim, append-only (§4.2). ``raw_text`` cambia solo per cancellazione."""

    ref: str
    scope: Scope
    role: Literal["user", "assistant"]
    actor: str | None
    raw_text: str
    observed_at: float
    trusted: bool = False
    conversation_id: str = ""
