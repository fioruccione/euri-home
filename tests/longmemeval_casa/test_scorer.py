"""Collaudo dell'harness LongMemEval casalingo con un driver in memoria.

Il driver in memoria è una mini-implementazione di riferimento della capsule per-attore:
serve a verificare che lo scorer separi recall e correttezza e che la privacy
multiutente regga per costruzione (la capsule di un attore contiene solo i suoi turni).
Non è il servizio reale: quello arriva in M1.
"""
from __future__ import annotations

import pathlib
import time

from tests.longmemeval_casa.dataset import Caso, carica
from tests.longmemeval_casa import runner

CASI = pathlib.Path(__file__).parent / "casi_m1.jsonl"
TTL_S = 6 * 3600
CAP = 12


class DriverInMemoria:
    """Capsule per-attore: ogni attore vede solo i propri turni, entro TTL e cap."""

    def __init__(self) -> None:
        self.turni: list[dict] = []   # {attore, ruolo, testo, etichetta, ts}
        self._t = time.time()

    def _append(self, attore, ruolo, testo, etichetta=None, ts=None):
        self._t += 1.0
        self.turni.append({"attore": attore, "ruolo": ruolo, "testo": testo,
                           "etichetta": etichetta, "ts": ts if ts is not None else self._t})

    def presenta(self, caso: Caso) -> None:
        for t in caso.setup:
            self._append(t.attore, t.ruolo, t.testo, t.etichetta, t.ts)

    def riavvia(self) -> None:
        pass  # in memoria la persistenza è intrinseca; prova la ripresa logica

    def capsule(self, attore: str) -> list[dict]:
        ora = self._t
        suoi = [t for t in self.turni if t["attore"] == attore and ora - t["ts"] <= TTL_S]
        return suoi[-CAP:]

    def chiedi(self, caso: Caso):
        cap = self.capsule(caso.domanda.attore)
        evidenza = [t["etichetta"] for t in cap if t["etichetta"]]
        contenuto = " ".join(t["testo"] for t in cap)
        # mini-oracolo: risponde solo con ciò che è nella PROPRIA capsule; altrimenti si astiene
        attesi = [s for s in caso.atteso.contiene if s.lower() in contenuto.lower()]
        if attesi:
            risposta = "Dalla nostra conversazione: " + ", ".join(attesi) + "."
        else:
            risposta = "Non lo so, non ho quel dato."
        return risposta, evidenza


def test_dataset_valido():
    casi = carica(CASI)
    assert len(casi) >= 4
    assert {c.categoria for c in casi} <= {"persistenza", "multi_sessione", "privacy_negativa"}


def test_tutti_i_casi_m1_passano_con_capsule_per_attore():
    casi = carica(CASI)
    esiti = runner.esegui(casi, DriverInMemoria)
    r = runner.riepilogo(esiti)
    assert r["passati"] == r["totale"], r


def test_privacy_per_costruzione_capsule():
    # Il segreto di flora non deve mai comparire nella capsule di saverio.
    d = DriverInMemoria()
    d._append("flora", "user", "Il codice del mio diario è 7781.", "segreto_flora")
    assert all("7781" not in t["testo"] for t in d.capsule("saverio"))
    assert any("7781" in t["testo"] for t in d.capsule("flora"))


def test_capsule_rispetta_cap_e_ttl():
    d = DriverInMemoria()
    for i in range(20):
        d._append("tizio", "user", f"turno {i}")
    assert len(d.capsule("tizio")) == CAP
    # turno oltre il TTL
    vecchio = {"attore": "tizio", "ruolo": "user", "testo": "vecchissimo",
               "etichetta": None, "ts": d._t - (TTL_S + 100)}
    d.turni.insert(0, vecchio)
    assert all(t["testo"] != "vecchissimo" for t in d.capsule("tizio"))


def test_astensione_riconosciuta():
    d = DriverInMemoria()
    risposta, _ = ("Non lo so, non ho quel dato.", [])
    from tests.longmemeval_casa.dataset import Atteso, Caso as C, Domanda, TurnoSetup
    caso = C(id="x", categoria="privacy_negativa", setup=(TurnoSetup("tizio", "user", "ciao"),),
             domanda=Domanda("tizio", "?"), atteso=Atteso(tipo="astensione"))
    ok, _ = runner._correttezza(caso, risposta)
    assert ok
