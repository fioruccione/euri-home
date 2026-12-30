"""Profili di comportamento di Euri Core.

La logica dei moduli derivati da Euri e' identica in entrambi i profili; cambiano
solo i *dati* (nomi, tabelle di rischio, radice dello scope):

* ``EURI_COMPAT`` riproduce Euri al commit f59ad17. Serve esclusivamente al
  replay dei casi golden della F0, per dimostrare l'equivalenza della logica.
* ``HOME`` e' il profilo di Euri Home (architettura v0.2). E' il default.

Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping


def _ro(d: dict) -> Mapping:
    return MappingProxyType(dict(d))


@dataclass(frozen=True)
class Policy:
    name: str
    # --- scope (§5)
    root_scope: str
    experiment_prefix: str
    # --- nomi (prima in config.py di Euri)
    owner_display_name: str
    owner_actor_id: str
    assistant_display_name: str
    # --- ranking epistemico (§3.3)
    source_risk_rank: Mapping[str, int]
    source_risk_default: int
    # --- memory_guard
    untrusted_sources: frozenset[str]
    # --- proiezione schematica
    schema_direct_sources: frozenset[str]
    schema_min_members: int = 3
    schema_max_members: int = 200
    schema_retrieval_max: int = 2
    schema_enabled: bool = True
    # --- recall temporale
    conversational_sources: frozenset[str] = field(default_factory=frozenset)
    derived_sources: frozenset[str] = field(default_factory=frozenset)


EURI_COMPAT = Policy(
    name="euri_compat",
    root_scope="personal",
    experiment_prefix="experiment_",
    owner_display_name="Silvio",
    owner_actor_id="silvio",
    assistant_display_name="Euri",
    source_risk_rank=_ro({
        "user": 0, "teach": 0, "obsidian_vault": 0,
        "conversation": 5, "episode": 5, "mobile_in": 5,
        "passive": 10, "loop2e": 15,
        "reflection": 25, "reaction": 25, "web": 30,
    }),
    source_risk_default=15,
    untrusted_sources=frozenset({"web", "mobile_in", "mobile"}),
    schema_direct_sources=frozenset({
        "user", "teach", "passive", "conversation", "obsidian_vault", "mobile_in",
    }),
    conversational_sources=frozenset({"user", "passive", "episode", "teach"}),
    derived_sources=frozenset({"loop2e"}),
)


HOME = Policy(
    name="home",
    root_scope="home",
    experiment_prefix="home:experiment_",
    owner_display_name="proprietario",
    owner_actor_id="proprietario",
    assistant_display_name="Euri",
    # Tabella §3.3 della v0.2. Le fonti di Euri non domestiche (web, obsidian,
    # loop2e, reaction) restano con il loro valore storico per sicurezza.
    source_risk_rank=_ro({
        "meter_reading": 0, "user": 0, "teach": 0,
        "statistic": 5, "ha_event": 5,
        "analysis": 10, "conversation": 10, "passive": 10,
        "dream": 25, "reflection": 25,
        "loop2e": 15, "reaction": 25, "web": 30, "mobile_in": 5,
    }),
    source_risk_default=15,
    # Invariato rispetto a Euri: l'estensione a dream/reflection e' la decisione
    # aperta B7 del rapporto F0 e non viene anticipata qui.
    untrusted_sources=frozenset({"web", "mobile_in", "mobile"}),
    schema_direct_sources=frozenset({
        "user", "teach", "passive", "conversation", "meter_reading",
    }),
    conversational_sources=frozenset({"user", "passive", "teach", "meter_reading"}),
    derived_sources=frozenset({"analysis"}),
)

DEFAULT_POLICY = HOME
