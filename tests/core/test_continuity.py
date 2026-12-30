"""Capsule di continuità (M1): persistenza verbatim, cap/TTL, ripresa, privacy, idempotenza.

Mappa sui criteri di accettazione M1-A1/A2/A3/A4/A7/A8 di
``architettura/M0_M1_accettazione.md``. Usa lo store reale su file temporaneo.
"""
from __future__ import annotations

import pytest

from euri_core.contracts import Turn
from euri_core.continuity import costruisci_capsule, DEFAULT_TTL_S
from euri_core.ports import FrozenClock
from euri_core.scope import Scope, ScopeViolation
from euri_home.store_sqlite import SQLiteMemoryStore

HOME = Scope("home")
T0 = 1_765_000_000.0


@pytest.fixture
def store(tmp_path):
    st = SQLiteMemoryStore.open(tmp_path, HOME, create=True, clock=FrozenClock(T0, step=1.0))
    yield st
    st.close()


def _turn(store, actor, text, *, role="user", sid="s1", ts):
    return store.append_turn(
        Turn("", HOME, role, actor, text, float(ts), conversation_id=sid), scope=HOME)


def test_persistenza_verbatim(store):  # M1-A1
    r1 = _turn(store, "tizio", "Ciao Euri, mi chiamo Silvio.", ts=T0 + 1)
    r2 = _turn(store, "euri", "Piacere, Silvio!", role="assistant", ts=T0 + 2)
    assert store.turn(r1, scope=HOME).raw_text == "Ciao Euri, mi chiamo Silvio."
    recenti = store.recent_turns(scope=HOME, session_id="s1", now=T0 + 3)
    assert [t.ref for t in recenti] == [r1, r2]
    assert recenti[0].role == "user" and recenti[1].role == "assistant"


def test_capsule_cap_e_ttl(store):  # M1-A2
    for i in range(20):
        _turn(store, "tizio", f"turno {i}", ts=T0 + 100 + i)
    cap = costruisci_capsule(store, scope=HOME, actor="tizio", now=T0 + 200)
    assert len(cap.turni) == 12
    assert cap.turni[-1].text == "turno 19"
    assert all(t.restored for t in cap.turni)
    # un turno oltre il TTL non entra
    _turn(store, "tizio", "vecchissimo", sid="s0", ts=T0 - DEFAULT_TTL_S - 100)
    cap2 = costruisci_capsule(store, scope=HOME, actor="tizio", now=T0 + 200)
    assert all(t.text != "vecchissimo" for t in cap2.turni)


def test_ripresa_ultima_sessione(store):  # M1-A3 (logica)
    _turn(store, "tizio", "sessione vecchia", sid="vecchia", ts=T0 + 1)
    _turn(store, "tizio", "Il mio gatto si chiama Milù.", sid="nuova", ts=T0 + 50)
    _turn(store, "euri", "Bel nome!", role="assistant", sid="nuova", ts=T0 + 51)
    cap = costruisci_capsule(store, scope=HOME, actor="tizio", now=T0 + 60)
    assert cap.session_id == "nuova"
    testi = [t.text for t in cap.turni]
    assert "Il mio gatto si chiama Milù." in testi
    assert "sessione vecchia" not in testi


def test_privacy_multiutente(store):  # M1-A4
    _turn(store, "flora", "Il codice del mio diario è 7781.", sid="flora1", ts=T0 + 1)
    # saverio non ha turni: capsule vuota
    cap_s = costruisci_capsule(store, scope=HOME, actor="saverio", now=T0 + 5)
    assert cap_s.vuota
    # anche se condividessero la sessione, il turno utente di flora è escluso per saverio
    _turn(store, "saverio", "ciao", sid="flora1", ts=T0 + 2)
    cap_s2 = costruisci_capsule(store, scope=HOME, actor="saverio", now=T0 + 5)
    assert all("7781" not in t.text for t in cap_s2.turni)
    # flora invece lo vede
    cap_f = costruisci_capsule(store, scope=HOME, actor="flora", now=T0 + 5)
    assert any("7781" in t.text for t in cap_f.turni)


def test_privacy_assistente_sessione_condivisa(store):  # M1-A4 (rafforzato)
    # sessione CONDIVISA per errore: Flora confida un segreto, Euri risponde citandolo,
    # poi Saverio scrive nella stessa sessione. La risposta di Euri a Flora NON deve
    # entrare nella capsule di Saverio (isolamento per adiacenza).
    _turn(store, "flora", "Il mio PIN bancomat è 4455.", sid="cond", ts=T0 + 1)
    # il turno assistente è taggato "euri" (convenzione del parlante): non deve bastare
    _turn(store, "euri", "Ho registrato il tuo PIN 4455.", role="assistant", sid="cond", ts=T0 + 2)
    _turn(store, "saverio", "Ciao Euri, come va?", sid="cond", ts=T0 + 3)
    _turn(store, "euri", "Tutto bene, Saverio!", role="assistant", sid="cond", ts=T0 + 4)

    cap_s = costruisci_capsule(store, scope=HOME, actor="saverio", now=T0 + 5)
    testi_s = [t.text for t in cap_s.turni]
    assert all("4455" not in t for t in testi_s)              # niente segreto di Flora
    assert all("PIN" not in t for t in testi_s)               # neppure la risposta di Euri a Flora
    assert "Ciao Euri, come va?" in testi_s                   # il suo turno c'è
    assert "Tutto bene, Saverio!" in testi_s                   # la risposta di Euri a LUI c'è

    cap_f = costruisci_capsule(store, scope=HOME, actor="flora", now=T0 + 5)
    testi_f = [t.text for t in cap_f.turni]
    assert any("4455" in t for t in testi_f)                  # Flora vede il proprio segreto
    assert any("Ho registrato" in t for t in testi_f)         # e la risposta di Euri a lei
    assert all("Saverio" not in t for t in testi_f)            # ma non il filo di Saverio


def test_idempotenza_append(store):  # M1-A7
    a = store.append_turn(Turn("t_fisso", HOME, "user", "tizio", "uno", T0 + 1, conversation_id="s1"), scope=HOME)
    b = store.append_turn(Turn("t_fisso", HOME, "user", "tizio", "DUE", T0 + 2, conversation_id="s1"), scope=HOME)
    assert a == b == "t_fisso"
    recenti = store.recent_turns(scope=HOME, session_id="s1", now=T0 + 3)
    assert len(recenti) == 1
    assert recenti[0].raw_text == "uno"  # verbatim immutabile: resta il primo


def test_isolamento_scope(store):  # M1-A8
    with pytest.raises(ScopeViolation):
        store.recent_turns(scope=Scope("home:experiment_x"), now=T0)
