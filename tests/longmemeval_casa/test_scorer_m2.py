"""LongMemEval casalingo M2: retrieval e risposta valutati SEPARATAMENTE, su dati isolati.

Ogni caso gira su uno store SQLite temporaneo dedicato (nessun contatto con la produzione).
Si pretende: recall completo dei nodi attesi, ZERO trapelati nei controlli negativi
(isolamento/temporale), e comportamento di risposta corretto (risposta/ipotesi/astensione).
"""
from __future__ import annotations

from pathlib import Path

from .scorer_m2 import esegui, riepilogo

CASI = Path(__file__).parent / "casi_m2.jsonl"


def test_retrieval_e_risposta_tutti_verdi():
    esiti = esegui(CASI)
    assert esiti, "nessun caso caricato"
    ko = [e for e in esiti if not (e.retrieval_ok and e.risposta_ok)]
    assert not ko, "casi KO:\n" + "\n".join("  %s [%s]: %s" % (e.caso_id, e.categoria, e.dettaglio)
                                             for e in ko)


def test_controlli_negativi_nessun_trapelamento():
    # i controlli negativi (personale altrui, superseduti, scaduti) non devono MAI emergere
    esiti = esegui(CASI)
    trapelati = [e for e in esiti if not e.negativi_ok]
    assert not trapelati, "trapelamenti:\n" + "\n".join("  %s: %s" % (e.caso_id, e.dettaglio)
                                                        for e in trapelati)


def test_riepilogo_separato():
    rep = riepilogo(esegui(CASI))
    # retrieval e risposta sono metriche DISTINTE, entrambe al 100% sui casi di test
    assert rep["retrieval_ok"] == rep["casi"]
    assert rep["risposta_ok"] == rep["casi"]
    assert rep["controlli_negativi_ok"] == rep["casi"]


def test_categorie_presenti():
    from .scorer_m2 import carica_m2
    cats = {c.categoria for c in carica_m2(CASI)}
    for attesa in {"recall", "privacy_negativa", "temporale", "evidenza_vs_deduzione", "astensione"}:
        assert attesa in cats, "manca la categoria %s" % attesa
