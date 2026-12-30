"""Strumenti comuni per i test dell'archivio SQLite (F2)."""
from __future__ import annotations

import sqlite3

import pytest

from euri_core.contracts import Evidence, MemoryRecord, Provenance, Turn
from euri_core.ports import FrozenClock
from euri_core.scope import Scope
from euri_home.store_sqlite import SQLiteMemoryStore

HOME = Scope("home")
EXP = Scope("home:experiment_x")
T0 = 1_765_000_000.0


@pytest.fixture
def clock():
    return FrozenClock(T0, step=1.0)


def _audited(directory, scope, clock):
    st = SQLiteMemoryStore.open(directory, scope, create=True, clock=clock)
    yield st
    try:
        st.close()
    except Exception:
        pass
    # Integrita' dopo ogni test (§5): si riapre il file e si fa l'audit completo.
    again = SQLiteMemoryStore.open(directory, scope, clock=clock)
    try:
        assert again.audit(scope=scope) == []
    finally:
        again.close()


@pytest.fixture
def home(tmp_path, clock):
    yield from _audited(tmp_path, HOME, clock)


@pytest.fixture
def exp(tmp_path, clock):
    yield from _audited(tmp_path, EXP, clock)


def raw(store) -> sqlite3.Connection:
    """Connessione diretta al file, fuori dallo store: simula un attacco o un errore."""
    conn = sqlite3.connect(str(store.path), isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def say(store, actor, text, *, role="user", scope=None):
    scope = scope or store.scope
    return store.append_turn(Turn("", scope, role, actor, text, 0.0), scope=scope)


def remember(store, content, *, source="user", actor=None, turn_ref=None, quote=None,
             modality="probable", evidence=(), derived_from=(), scope=None, **kw):
    scope = scope or store.scope
    ev = list(evidence)
    if turn_ref and quote:
        ev.insert(0, Evidence("turn", f"turn:{turn_ref}", quote=quote))
    rec = MemoryRecord("", scope, content,
                       Provenance(source, actor, turn_ref, None, tuple(derived_from)),
                       modality=modality, evidence=tuple(ev), **kw)
    return store.save(rec, scope=scope)


def file_bytes(store) -> dict[str, bytes]:
    """Tutti i file dell'archivio: database, WAL, shm e giornale delle cancellazioni."""
    out = {}
    for f in store.path.parent.iterdir():
        if f.name.startswith(store.scope.file_stem):
            out[f.name] = f.read_bytes()
    return out
