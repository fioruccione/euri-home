"""Recupero dual-channel (M2): provenienza, evidenza/deduzione, validità temporale,
isolamento per attore, locator, knowledge-gap. Store reale su file temporaneo, deterministico.
"""
from __future__ import annotations

import pytest

from euri_core.contracts import MemoryRecord, Provenance, Turn
from euri_core.ports import FrozenClock
from euri_core.recall import (DA_VERIFICARE, DEDUZIONE, EVIDENZA, etichetta_provenienza,
                              recupera)
from euri_core.scope import Scope
from euri_home.store_sqlite import SQLiteMemoryStore

HOME = Scope("home")
T0 = 1_765_000_000.0


@pytest.fixture
def store(tmp_path):
    st = SQLiteMemoryStore.open(tmp_path, HOME, create=True, clock=FrozenClock(T0, step=1.0))
    yield st
    st.close()


def _mem(store, mid, text, *, source="user", actor=None, modality="asserted",
         created=T0 + 1, expires=None, requires=False, turn_ref=None):
    return store.save(MemoryRecord(
        mid, HOME, text, Provenance(source, actor, turn_ref), modality=modality,
        durability="reusable", knowledge_class="observation", created_at=created,
        expires_at=expires, requires_verification=requires), scope=HOME)


def _turn(store, ref, actor, text, *, role="user", sid="s1", ts=T0 + 1):
    return store.append_turn(Turn(ref, HOME, role, actor, text, float(ts), role == "user", sid),
                             scope=HOME)


def test_etichette_provenienza():
    assert etichetta_provenienza("user", "flora", "flora") == "detto da te"
    assert etichetta_provenienza("user", "flora", "saverio") == "detto da flora"
    assert etichetta_provenienza("user", None, "flora") == "indicato in casa"
    assert etichetta_provenienza("ha_event", None, "flora") == "da un sensore di casa"
    assert "elaborazione interna" in etichetta_provenienza("reflection", None, "flora")


def test_evidenza_vs_deduzione(store):
    _mem(store, "m_ev", "La caldaia è una Vaillant 2019.", source="user", modality="asserted")
    _mem(store, "m_ded", "A Flora forse piace il tè verde.", source="conversation",
         actor="flora", modality="probable")
    _mem(store, "m_ver", "Il contatore segna 1234.", source="user", modality="asserted",
         requires=True)
    r = recupera(store, scope=HOME, actor="flora", query="caldaia Vaillant tè verde contatore",
                 now=T0 + 10)
    per_id = {f.id: f for f in r.fatti}
    assert per_id["m_ev"].stato == EVIDENZA
    assert per_id["m_ded"].stato == DEDUZIONE
    assert per_id["m_ver"].stato == DA_VERIFICARE
    assert r.ha_evidenza()


def test_validita_temporale(store):
    _mem(store, "m_live", "Promemoria attivo caldaia.", source="user", modality="asserted",
         created=T0 + 1, expires=T0 + 100)
    _mem(store, "m_old", "Vecchia nota caldaia.", source="user", modality="asserted",
         created=T0 + 1, expires=T0 + 5)
    vivi = recupera(store, scope=HOME, actor="flora", query="caldaia", now=T0 + 10)
    assert {f.id for f in vivi.fatti} == {"m_live"}          # lo scaduto non emerge
    # tutte le date sono assolute (nessun "recente")
    assert all(f.quando.count("-") == 2 for f in vivi.fatti)


def test_superseded_fuori(store):
    a = _mem(store, "m_a", "Il wifi è su canale 6.", source="user", modality="asserted")
    b = _mem(store, "m_b", "Il wifi è su canale 11.", source="user", modality="asserted",
             created=T0 + 2)
    store.supersede(a, b, scope=HOME)
    r = recupera(store, scope=HOME, actor="flora", query="wifi canale", now=T0 + 10)
    assert {f.id for f in r.fatti} == {"m_b"}


def test_isolamento_personale(store):
    _mem(store, "m_flora", "Il PIN del diario di Flora è 7781.", source="user", actor="flora",
         modality="asserted")
    _mem(store, "m_casa", "Il portone si apre con la chiave grande.", source="user",
         actor=None, modality="asserted")
    r_flora = recupera(store, scope=HOME, actor="flora", query="PIN diario portone chiave",
                      now=T0 + 10)
    r_saverio = recupera(store, scope=HOME, actor="saverio", query="PIN diario portone chiave",
                        now=T0 + 10)
    assert {f.id for f in r_flora.fatti} == {"m_flora", "m_casa"}
    assert {f.id for f in r_saverio.fatti} == {"m_casa"}        # NON vede il personale di flora
    assert all("7781" not in f.testo for f in r_saverio.fatti)


def test_canale_verbatim_e_isolamento(store):
    _turn(store, "u_flora", "flora", "Il mio numero di scarpe è 42.", sid="s1", ts=T0 + 1)
    _turn(store, "u_saverio", "saverio", "Gioco a calcio il martedì.", sid="s2", ts=T0 + 2)
    r_flora = recupera(store, scope=HOME, actor="flora", query="scarpe calcio numero martedì",
                      now=T0 + 10)
    testi = [v.testo for v in r_flora.verbatim]
    assert any("scarpe" in t for t in testi)                 # il suo verbatim
    assert all("calcio" not in t for t in testi)             # non quello di saverio
    assert all(v.stato == EVIDENZA for v in r_flora.verbatim)  # turni utente = evidenza
    assert r_flora.verbatim[0].chi == "tu"


def test_locator_deduzione_porta_verbatim(store):
    # una deduzione (probable) con turn_ref d'origine: il verbatim grezzo viaggia con essa.
    # Il turno NON è trovabile dalla ricerca diretta (nessuna parola della query): entra
    # SOLO come locator della deduzione.
    tref = _turn(store, "t_src", "flora", "Sto pensando a una macchina nuova.", ts=T0 + 1)
    _mem(store, "m_ded", "Flora valuta un cambio di veicolo.", source="conversation",
         actor="flora", modality="probable", turn_ref=tref)
    r = recupera(store, scope=HOME, actor="flora", query="cambio veicolo valuta", now=T0 + 10)
    loc = [v for v in r.verbatim if v.locator]
    assert any("macchina nuova" in v.testo for v in loc)      # il turno d'origine è incluso
    assert all(v.stato == EVIDENZA for v in loc if v.chi == "tu")


def test_knowledge_gap_e_solo_deduzione(store):
    # nessuna copertura -> gap
    vuoto = recupera(store, scope=HOME, actor="flora", query="quando scade l'assicurazione",
                     now=T0 + 10)
    assert vuoto.vuoto and vuoto.knowledge_gap and not vuoto.ha_evidenza()
    # solo deduzione -> non è gap ma non c'è evidenza
    _mem(store, "m_ded", "Forse l'assicurazione scade a giugno.", source="conversation",
         actor="flora", modality="probable")
    solod = recupera(store, scope=HOME, actor="flora", query="quando scade l'assicurazione",
                     now=T0 + 10)
    assert not solod.knowledge_gap
    assert solod.solo_deduzione
    assert not solod.ha_evidenza()


def test_passive_escluso_dalla_base(store):
    _mem(store, "m_pass", "Nota passiva sul meteo.", source="passive", modality="probable")
    r = recupera(store, scope=HOME, actor="flora", query="meteo nota passiva", now=T0 + 10)
    assert all(f.id != "m_pass" for f in r.fatti)             # il passive non entra nella base
