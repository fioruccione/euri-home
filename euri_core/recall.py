"""Recupero dual-channel (M2) — RAG in SOLA LETTURA su FTS5, senza embedding.

Equivalente domestico di ``core/rag_context.py`` + ``core/dual_channel*.py`` dell'Euri
originale (riferimento architetturale), adattato a SQLite e al multiutente. Principi
conservati dal documento canonico (§6):

- **Due canali distinti** che NON condividono candidati né ranking:
    * canale A (*fatti*): memorie rilevanti (FTS su ``memories``), esclusa ``source=passive``;
    * canale B (*verbatim*): turni grezzi rilevanti (FTS su ``turns``) + i turni-origine
      (``turn_ref``) dei fatti **dedotti** — è il "locator" dell'originale: una deduzione
      porta con sé l'evidenza grezza da cui nasce, non la sostituisce.
- **Provenienza sempre visibile** (``etichetta_provenienza``): descrive l'origine, NON
  assegna verità né affidabilità, NON cambia ranking/selezione (§6 metacognizione).
- **Evidenza vs deduzione** esplicita: un fatto ``asserted`` verificabile è evidenza; un
  fatto ``probable`` o prodotto da elaborazione interna è deduzione; ``requires_verification``
  → "da verificare". Un turno utente è ciò che la persona ha affermato (evidenza di dire);
  un turno assistente è una risposta passata di Euri (deduzione, non prova esterna).
- **Validità temporale**: superseduti/scaduti/quarantena/cancellati non emergono (lo fa lo
  store); le date sono rese **assolute**, mai "recente/verificato" oltre i metadati (§14).
- **Isolamento per attore**: il personale di un altro attore non emerge; i fatti condivisi
  di casa (``actor`` nullo) sì (lo applica lo store; qui si ribadisce sul locator).
- **Knowledge-gap** osservativo: se manca copertura, lo si segnala; NON attiva ricerche,
  tool o Dream (quelli restano disattivati). "Modello propone, codice valida".

Sola lettura: nessun ``touch``, nessun rinnovo TTL, nessuna scrittura.

Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass

from .continuity import SESSIONE_RICORDI
from .contracts import MODEL_OUTPUT_SOURCES
from .ports import MemoryStore
from .ricerca_it import (
    chiede_parole_di_euri, chiede_un_ricordo, parole_da_cercare, solo_domanda,
)
from .scope import Scope

DEFAULT_CAP_FATTI = 6
DEFAULT_CAP_VERBATIM = 4
VICINI_S = 5 * 60.0            # turni della stessa conversazione attorno a quello trovato

_MARCATORE_REDAZIONE = "[rimosso]"   # rispecchia store_sqlite.REDACTED (turno cancellato)

# stati epistemici
EVIDENZA = "evidenza"
DEDUZIONE = "deduzione"
DA_VERIFICARE = "da_verificare"

_DEDUZIONE_SOURCES = MODEL_OUTPUT_SOURCES | {"passive", "analysis"}


def _iso(ts: float | None) -> str:
    if not ts:
        return "data ignota"
    return _dt.datetime.fromtimestamp(float(ts), tz=_dt.timezone.utc).strftime("%Y-%m-%d")


def etichetta_provenienza(source: str, actor: str | None, richiedente: str) -> str:
    """Etichetta naturale dell'origine (descrive, non certifica)."""
    if source in ("user", "teach"):
        verbo = "insegnato" if source == "teach" else "detto"
        if actor == richiedente:
            return f"{verbo} da te"
        if actor:
            return f"{verbo} da {actor}"
        return "indicato in casa"
    return {
        "conversation": "da una conversazione",
        "passive": "da un'annotazione automatica",
        "ha_event": "da un sensore di casa",
        "statistic": "da una misura",
        "meter_reading": "da una misura",
        "analysis": "da un'analisi di Euri",
        "dream": "da un'elaborazione interna di Euri",
        "reflection": "da un'elaborazione interna di Euri",
    }.get(source, f"origine: {source}")


def _stato_epistemico(modality: str, source: str, requires_verification: bool) -> str:
    if requires_verification:
        return DA_VERIFICARE
    if modality == "asserted" and source not in _DEDUZIONE_SOURCES:
        return EVIDENZA
    return DEDUZIONE


@dataclass(frozen=True)
class FattoRecuperato:
    id: str
    testo: str
    provenienza: str
    stato: str                 # EVIDENZA | DEDUZIONE | DA_VERIFICARE
    quando: str                # data assoluta
    actor: str | None
    modality: str
    source: str
    fonte_turno: str | None    # turn_ref di origine (locator verso il verbatim)


@dataclass(frozen=True)
class VerbatimRecuperato:
    turn_ref: str
    testo: str
    chi: str                   # "tu" | nome attore | "Euri"
    stato: str                 # EVIDENZA (utente) | DEDUZIONE (assistente)
    provenienza: str
    quando: str
    locator: bool = False      # True se arriva da un fatto dedotto (non dalla ricerca diretta)
    quando_ts: float = 0.0     # epoch del turno: giorno e ora locali li scrive chi compone il prompt


@dataclass(frozen=True)
class Recall:
    scope: str
    actor: str
    query: str
    fatti: tuple               # canale A
    verbatim: tuple            # canale B
    knowledge_gap: bool        # nessuna copertura rilevante
    solo_deduzione: bool       # copertura presente, ma nessuna evidenza (solo deduzioni)

    @property
    def vuoto(self) -> bool:
        return not self.fatti and not self.verbatim

    def ha_evidenza(self) -> bool:
        return any(f.stato == EVIDENZA for f in self.fatti) or \
               any(v.stato == EVIDENZA for v in self.verbatim)


def _fatto_da_record(rec, richiedente) -> FattoRecuperato:
    prov = rec.provenance
    return FattoRecuperato(
        id=rec.id,
        testo=rec.content,
        provenienza=etichetta_provenienza(prov.source, prov.actor, richiedente),
        stato=_stato_epistemico(rec.modality, prov.source, rec.requires_verification),
        quando=_iso(rec.created_at),
        actor=prov.actor,
        modality=rec.modality,
        source=prov.source,
        fonte_turno=prov.turn_ref,
    )


def _verbatim_da_turno(t, richiedente, *, locator=False) -> VerbatimRecuperato:
    if t.role == "user":
        chi = "tu" if t.actor == richiedente else (t.actor or "in casa")
        stato = EVIDENZA
        prov = etichetta_provenienza("user", t.actor, richiedente)
    else:
        chi = "Euri"
        stato = DEDUZIONE
        prov = "risposta passata di Euri"
    return VerbatimRecuperato(turn_ref=t.ref, testo=t.raw_text, chi=chi, stato=stato,
                              provenienza=prov, quando=_iso(t.observed_at), locator=locator,
                              quando_ts=float(t.observed_at or 0.0))


def _vale_come_prova(store, scope, t) -> bool:
    """Una domanda su cio' che ci si e' detti non e' una testimonianza, e nemmeno la risposta che le ha dato Euri: se ha detto
    «si', me l'avevi spiegato» per errore, ritrovarla fra i ricordi la farebbe diventare vera."""
    if t.role == "user":
        return t.trusted
    domanda = store.turn(t.ref[:-1] + "u", scope=scope) if t.ref.endswith(":a") else None
    return domanda is None or domanda.trusted


def _cerca_turni(store, *, scope, actor, query, now, cap):
    """Turni pertinenti in ordine di priorita'. Prima cio' che ha detto la persona; le risposte
    passate di Euri solo se si chiede di quelle o se non c'e' altro (possono contenere errori, e
    riproporle li consolida). Accanto ai turni trovati, i messaggi vicini della stessa persona
    nella stessa conversazione: chi dice «domani vado al cinema» spesso scrive il titolo dopo."""
    parole = parole_da_cercare(query)
    if not parole:
        return []
    trovati = [t for t in store.search_turns(" ".join(parole), scope=scope, actor=actor, now=now, limit=40)
               if t.raw_text and t.raw_text != _MARCATORE_REDAZIONE and t.conversation_id != SESSIONE_RICORDI
               and _vale_come_prova(store, scope, t)]
    di_euri = [t for t in trovati if t.role != "user"]
    persona = [t for t in trovati if t.role == "user"]
    def domanda(t):
        return solo_domanda(t.raw_text)
    # le vecchie domande «ricordi…?» ripetono l'argomento senza dire nulla: in fondo
    persona.sort(key=lambda t: chiede_un_ricordo(t.raw_text) or domanda(t))
    if chiede_parole_di_euri(query):
        return (di_euri[:2] + persona)[:cap]
    if not persona:
        return di_euri[:1]
    scelti = persona[:max(1, cap // 2)]
    refs = {t.ref for t in scelti}
    # i vicini non tolgono il posto a cio' che la ricerca ha trovato: «ti ricordi…?» finiva per ricordare meno di «…?»
    riservati = min(len(persona) - len(scelti), (cap - len(scelti)) // 2)
    # se non chiede di ricordare bastano i vicini del turno piu' pertinente: gli altri fanno rumore
    for t in list(scelti) if chiede_un_ricordo(query) else scelti[:1]:
        if len(scelti) >= cap - riservati or not t.conversation_id or domanda(t):
            continue
        filo = store.recent_turns(scope=scope, actor=actor, session_id=t.conversation_id, limit=400, now=now)
        vicini = sorted((v for v in filo if v.role == "user" and v.trusted and v.ref not in refs and v.raw_text and not domanda(v)
                         and v.raw_text != _MARCATORE_REDAZIONE
                         and abs(v.observed_at - t.observed_at) <= VICINI_S),
                        key=lambda v: abs(v.observed_at - t.observed_at))
        for v in vicini[:cap - riservati - len(scelti)]:
            refs.add(v.ref); scelti.append(v)
    for t in persona:
        if len(scelti) >= cap:
            break
        if t.ref not in refs:
            refs.add(t.ref); scelti.append(t)
    return scelti


def recupera(store: MemoryStore, *, scope: Scope, actor: str, query: str,
             now: float | None = None, cap_fatti: int = DEFAULT_CAP_FATTI,
             cap_verbatim: int = DEFAULT_CAP_VERBATIM) -> Recall:
    """Compone il contesto dual-channel per (scope, actor, query). Sola lettura.

    I due canali fanno retrieval **indipendenti**. Il canale B aggiunge, in coda, i turni
    d'origine dei fatti *dedotti* (locator), con isolamento per attore riverificato.
    """
    if not actor:
        raise ValueError("actor obbligatorio per il recall (privacy multiutente)")

    # --- canale A: fatti (esclude passive) ----------------------------------
    parole = parole_da_cercare(query)          # senza argomento niente fatti: un «di» in comune non basta
    records = [] if not parole else store.recall_memories(" ".join(parole), scope=scope, actor=actor, now=now, limit=cap_fatti)
    fatti = tuple(_fatto_da_record(r, actor) for r in records)

    # --- canale B: verbatim (ricerca diretta, indipendente dal canale A) ----
    turni = _cerca_turni(store, scope=scope, actor=actor, query=query, now=now, cap=cap_verbatim)
    visti = set()
    verbatim: list[VerbatimRecuperato] = []
    for t in turni:
        if t.ref not in visti:
            visti.add(t.ref)
            verbatim.append(_verbatim_da_turno(t, actor))

    # --- locator: una deduzione porta con sé il suo turno d'origine ---------
    for f in fatti:
        if f.stato != EVIDENZA and f.fonte_turno and f.fonte_turno not in visti:
            t = store.turn(f.fonte_turno, scope=scope)
            # isolamento riverificato sul turno localizzato; esclude i turni redatti (erasure)
            if (t is not None and t.actor in (actor, None)
                    and t.raw_text and t.raw_text != _MARCATORE_REDAZIONE):
                visti.add(t.ref)
                verbatim.append(_verbatim_da_turno(t, actor, locator=True))

    verbatim_t = tuple(verbatim)

    # --- knowledge-gap (osservativo, deterministico) ------------------------
    vuoto = not fatti and not verbatim_t
    ha_ev = any(f.stato == EVIDENZA for f in fatti) or any(v.stato == EVIDENZA for v in verbatim_t)
    return Recall(scope=scope.value, actor=actor, query=query, fatti=fatti, verbatim=verbatim_t,
                  knowledge_gap=vuoto, solo_deduzione=(not vuoto and not ha_ev))
