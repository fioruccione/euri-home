"""Porte di Euri Core: tutto cio' che il nucleo chiede al mondo esterno.

Euri Core non legge l'orologio di sistema, non genera id casuali, non apre
connessioni e non conosce il modello: riceve questi servizi da qui. Le
implementazioni concrete (SQLite, llama-server, Home Assistant) stanno in
``euri_home`` e non vengono mai importate dal nucleo.

Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import datetime as _dt
import time as _time
import uuid as _uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:  # solo per i tipi: il nucleo non dipende dallo store
    from .contracts import Evidence, MemoryRecord, Turn
    from .erasure import ErasurePlan, ErasureSelector
    from .scope import Scope


# --------------------------------------------------------------------------- Clock

@runtime_checkable
class Clock(Protocol):
    """Orologio e generatore di id. Unica fonte di tempo e di casualita' del nucleo."""

    def time(self) -> float: ...
    def now(self, tz: _dt.tzinfo) -> _dt.datetime: ...
    def uuid4(self) -> _uuid.UUID: ...


class SystemClock:
    """Orologio reale (produzione)."""

    def time(self) -> float:
        return _time.time()

    def now(self, tz: _dt.tzinfo) -> _dt.datetime:
        return _dt.datetime.now(tz)

    def uuid4(self) -> _uuid.UUID:
        return _uuid.uuid4()


class FrozenClock:
    """Orologio deterministico per test e replay.

    Riproduce esattamente il regime "orologio congelato" della F0: ogni lettura
    del tempo avanza di ``step`` secondi *prima* di restituire il valore, ``now()``
    e' una lettura del tempo, gli UUID sono un contatore con prefisso ``0xF0``.
    """

    def __init__(self, t: float, u: int = 0, *, step: float = 0.001):
        self.t = float(t)
        self.u = int(u)
        self.step = float(step)

    def time(self) -> float:
        self.t += self.step
        return self.t

    def now(self, tz: _dt.tzinfo) -> _dt.datetime:
        return _dt.datetime.fromtimestamp(self.time(), tz=tz)

    def uuid4(self) -> _uuid.UUID:
        self.u += 1
        return _uuid.UUID(int=(0xF0 << 120) | self.u, version=4)


class FixedNowClock(FrozenClock):
    """Come FrozenClock, ma ``now()`` restituisce sempre lo stesso istante."""

    def __init__(self, fixed: _dt.datetime, *, u: int = 0):
        super().__init__(fixed.timestamp(), u)
        self.fixed = fixed

    def now(self, tz: _dt.tzinfo) -> _dt.datetime:
        return self.fixed.astimezone(tz)


SYSTEM_CLOCK = SystemClock()


# ----------------------------------------------------------------------- LLMClient

@dataclass(frozen=True)
class LLMMessage:
    role: str          # "system" | "user" | "assistant"
    content: str


@dataclass(frozen=True)
class LLMResponse:
    text: str                                  # contenuto finale, ragionamento escluso
    reasoning: str = ""                        # mai salvato in memoria (§9)
    finish_reason: str = ""
    usage: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class LLMClient(Protocol):
    """Backend compatibile OpenAI (llama-server). Implementato in euri_home (F4)."""

    def complete(
        self,
        messages: list[LLMMessage],
        *,
        max_tokens: int,
        temperature: float = 0.0,
        json_schema: dict | None = None,
        timeout_s: float = 30.0,
    ) -> LLMResponse: ...


class LLMUnavailable(RuntimeError):
    """Il modello non risponde: il chiamante passa al percorso deterministico."""


# ---------------------------------------------------------------------- MemoryStore

@runtime_checkable
class MemoryStore(Protocol):
    """Contratto uniformato (§3.1): ``scope`` obbligatorio e con nome in ogni metodo.

    Uno store e' legato a un solo scope all'apertura; uno scope diverso solleva
    ``ScopeViolation`` prima di toccare il database. Implementazione SQLite in F2.
    """

    scope: "Scope"

    def save(self, record: "MemoryRecord", *, scope: "Scope") -> str | None: ...
    def get(self, memory_id: str, *, scope: "Scope") -> "MemoryRecord | None": ...
    def search(self, query: str, *, scope: "Scope", limit: int) -> "list[MemoryRecord]": ...
    def by_timerange(self, start: float, end: float, *, scope: "Scope") -> "list[MemoryRecord]": ...
    def supersede(self, old_id: str, new_id: str, *, scope: "Scope") -> bool: ...
    def quarantine(self, ids: list[str], reason: str, *, scope: "Scope") -> None: ...
    def add_evidence(self, memory_id: str, ev: "Evidence", *, scope: "Scope") -> None: ...
    def append_turn(self, turn: "Turn", *, scope: "Scope") -> str: ...
    def turn(self, turn_ref: str, *, scope: "Scope") -> "Turn | None": ...
    def recent_turns(self, *, scope: "Scope", actor: str | None = None,
                     session_id: str | None = None, within_s: float | None = None,
                     limit: int = 12, now: float | None = None) -> "list[Turn]": ...
    def search_turns(self, query: str, *, scope: "Scope", actor: str | None = None,
                     within_s: float | None = None, now: float | None = None,
                     limit: int = 12) -> "list[Turn]": ...
    def recall_memories(self, query: str, *, scope: "Scope", actor: str | None = None,
                        now: float | None = None, limit: int = 8,
                        include_passive: bool = False) -> "list[MemoryRecord]": ...
    def plan_erasure(self, selector: "ErasureSelector", *, scope: "Scope") -> "ErasurePlan": ...
    def execute_erasure(self, plan: "ErasurePlan", authorization_id: str, *, scope: "Scope") -> dict: ...
