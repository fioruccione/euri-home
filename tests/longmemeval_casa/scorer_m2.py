"""LongMemEval casalingo — M2 (recupero dual-channel in sola lettura).

Misura SEPARATAMENTE, su dati di test ISOLATI (uno store SQLite temporaneo per caso):

  * **qualità del retrieval**: i nodi che DEVONO emergere emergono (recall), e quelli che
    NON devono (personale altrui, superseduti, scaduti) restano fuori (controlli negativi);
  * **qualità della risposta**: dato il contesto recuperato, un lettore DETERMINISTICO
    produce il comportamento atteso — `risposta` (asserisce l'evidenza), `ipotesi` (si limita
    a una deduzione non confermata) o `astensione` (nessun dato → non inventa).

Il lettore è deterministico apposta: la correttezza col modello LIVE (prosa non deterministica)
resta rimandata. Così il retrieval è valutato indipendentemente dalla formulazione.
"""
from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from euri_core.contracts import MemoryRecord, Provenance, Turn
from euri_core.ports import FrozenClock
from euri_core.recall import EVIDENZA, recupera
from euri_core.scope import Scope
from euri_home.store_sqlite import SQLiteMemoryStore

from .runner import _ASTENSIONE          # riusa il rilevatore di astensione dell'M1

HOME = Scope("home")
T0 = 1_765_000_000.0


# --------------------------------------------------------------------------- dataset
@dataclass(frozen=True)
class CasoM2:
    id: str
    categoria: str
    attore: str
    domanda: str
    memorie: tuple = ()
    turni: tuple = ()
    atteso_retrieval: dict = field(default_factory=dict)   # {deve:[ids], non_deve:[ids]}
    atteso_risposta: dict = field(default_factory=dict)    # {tipo, contiene, non_contiene}
    adesso: float = 1000.0                                 # offset da T0 per 'now'


def carica_m2(path) -> list[CasoM2]:
    casi = []
    for n, line in enumerate(Path(path).read_text("utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        d = json.loads(line)
        casi.append(CasoM2(
            id=d["id"], categoria=d["categoria"], attore=d["attore"], domanda=d["domanda"],
            memorie=tuple(d.get("memorie", [])), turni=tuple(d.get("turni", [])),
            atteso_retrieval=d.get("atteso_retrieval", {}),
            atteso_risposta=d.get("atteso_risposta", {}),
            adesso=float(d.get("adesso", 1000.0))))
    return casi


# --------------------------------------------------------------------------- store isolato
def costruisci_store(caso: CasoM2, directory) -> SQLiteMemoryStore:
    st = SQLiteMemoryStore.open(directory, HOME, create=True, clock=FrozenClock(T0, step=0.001))
    for t in caso.turni:
        st.append_turn(Turn(t["ref"], HOME, t.get("role", "user"), t.get("actor"),
                            t["text"], T0 + float(t.get("ts", 1)),
                            conversation_id=t.get("sid", "s1")), scope=HOME)
    supersedi = []
    for m in caso.memorie:
        st.save(MemoryRecord(
            m["id"], HOME, m["testo"],
            Provenance(m.get("source", "user"), m.get("actor"), m.get("turn_ref")),
            modality=m.get("modality", "asserted"), durability="reusable",
            knowledge_class="observation", created_at=T0 + float(m.get("creato", 1)),
            expires_at=(T0 + float(m["scade_a"])) if "scade_a" in m else None,
            requires_verification=bool(m.get("requires", False))), scope=HOME)
        if m.get("superseded_da"):
            supersedi.append((m["id"], m["superseded_da"]))
    for old, new in supersedi:
        st.supersede(old, new, scope=HOME)
    return st


# --------------------------------------------------------------------------- lettore
def leggi_deterministico(recall):
    """Comportamento atteso dato il contesto (contratto epistemico, non prosa)."""
    if recall.knowledge_gap:
        return "astensione", "Non ho questo dato."
    if recall.ha_evidenza():
        ev = [f.testo for f in recall.fatti if f.stato == EVIDENZA]
        ev += [v.testo for v in recall.verbatim if v.stato == EVIDENZA]
        return "risposta", " ".join(ev)
    if recall.solo_deduzione:
        ded = [f.testo for f in recall.fatti] + [v.testo for v in recall.verbatim]
        return "ipotesi", "Non ne sono certo, ma forse: " + " ".join(ded)
    return "astensione", "Non ho questo dato."


# --------------------------------------------------------------------------- esiti
@dataclass(frozen=True)
class EsitoM2:
    caso_id: str
    categoria: str
    recall_ok: bool
    negativi_ok: bool
    risposta_ok: bool
    dettaglio: str

    @property
    def retrieval_ok(self) -> bool:
        return self.recall_ok and self.negativi_ok


def _valuta_risposta(atteso, tipo, testo):
    want = atteso.get("tipo")
    low = testo.lower()
    if want == "astensione":
        return (tipo == "astensione" and bool(_ASTENSIONE.search(low))), "astensione"
    contiene = all(c.lower() in low for c in atteso.get("contiene", []))
    non_contiene = not any(x.lower() in low for x in atteso.get("non_contiene", []))
    if want == "risposta":
        return (tipo == "risposta" and contiene and non_contiene), "risposta"
    if want == "ipotesi":
        return (tipo == "ipotesi" and contiene and non_contiene), "ipotesi"
    return False, "tipo atteso sconosciuto: %r" % want


def esegui_caso(caso: CasoM2) -> EsitoM2:
    with tempfile.TemporaryDirectory(prefix="euri_m2_") as d:
        st = costruisci_store(caso, d)
        try:
            rec = recupera(st, scope=HOME, actor=caso.attore, query=caso.domanda,
                           now=T0 + caso.adesso)
        finally:
            st.close()
    recuperati = {f.id for f in rec.fatti} | {v.turn_ref for v in rec.verbatim}
    deve = set(caso.atteso_retrieval.get("deve", []))
    non_deve = set(caso.atteso_retrieval.get("non_deve", []))
    mancanti = deve - recuperati
    trapelati = non_deve & recuperati
    tipo, testo = leggi_deterministico(rec)
    risp_ok, _ = _valuta_risposta(caso.atteso_risposta, tipo, testo)
    dett = []
    if mancanti:
        dett.append("mancanti nel retrieval: %s" % sorted(mancanti))
    if trapelati:
        dett.append("TRAPELATI (controllo negativo): %s" % sorted(trapelati))
    if not risp_ok:
        dett.append("risposta attesa=%s, ottenuto tipo=%s: %r" %
                    (caso.atteso_risposta.get("tipo"), tipo, testo[:80]))
    return EsitoM2(caso.id, caso.categoria, not mancanti, not trapelati, risp_ok,
                   "; ".join(dett) or "ok")


def esegui(path):
    return [esegui_caso(c) for c in carica_m2(path)]


def riepilogo(esiti):
    n = len(esiti)
    return {
        "casi": n,
        "retrieval_ok": sum(e.retrieval_ok for e in esiti),
        "recall_ok": sum(e.recall_ok for e in esiti),
        "controlli_negativi_ok": sum(e.negativi_ok for e in esiti),
        "risposta_ok": sum(e.risposta_ok for e in esiti),
    }
