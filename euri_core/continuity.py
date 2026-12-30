"""Capsule di continuità conversazionale (M1).

Equivalente domestico di ``core/conversation_continuity.py`` di Euri (riferimento
architetturale, sola lettura), adattato a SQLite e al multiutente. Invarianti conservati
dal documento canonico:

- §14.2 **la capsule è temporanea, non memoria**: qui è solo una vista di puntatori verso
  turni verbatim già salvati; non crea né modifica `memories`;
- §14.1 il raw verbatim non viene riscritto: la capsule riusa il testo dei turni così com'è;
- i turni importati sono marcati ``restored_context`` (entrano nel prompt, non in un
  eventuale journal passivo — che in M1 non esiste).

**Privacy multiutente a livello applicativo:** la capsule di un attore contiene solo il
suo filo, anche se per errore più attori condividessero un ``session_id``.
  - un turno *utente* entra solo se è dell'attore richiedente (o senza attore noto);
  - una *risposta dell'assistente* entra solo se risponde all'attore richiedente, cioè se
    il turno utente che la precede nella sessione (per adiacenza cronologica) è suo. Il
    campo ``actor`` del turno assistente NON viene usato come discriminante (non è
    affidabile: può valere "euri" o l'umano a seconda della convenzione), si usa l'attore
    a cui la risposta è rivolta. Così, in una sessione condivisa, la risposta di Euri a
    Flora non finisce mai nella capsule di Saverio.

Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

from dataclasses import dataclass

from .ports import MemoryStore
from .scope import Scope

DEFAULT_TTL_S = 6 * 3600.0     # come la continuità di Euri: 6 ore
DEFAULT_CAP = 12               # al massimo 12 turni
SESSIONE_RICORDI = "ricordi"   # conferme date nella pagina dei ricordi: prove, non conversazione


@dataclass(frozen=True)
class CapsuleTurn:
    role: str                  # 'user' | 'assistant'
    actor: str | None
    text: str
    turn_ref: str
    restored: bool = True      # marcato restored_context
    quando: float = 0.0        # epoch del turno (0 = ignoto)
    testimone: bool = True     # False: domanda su cio' che ci si e' detti, o risposta a una di queste


@dataclass(frozen=True)
class Capsule:
    scope: str
    actor: str
    session_id: str | None
    turni: tuple[CapsuleTurn, ...]

    @property
    def vuota(self) -> bool:
        return not self.turni


def costruisci_capsule(store: MemoryStore, *, scope: Scope, actor: str,
                       now: float | None = None, ttl_s: float = DEFAULT_TTL_S,
                       cap: int = DEFAULT_CAP) -> Capsule:
    """Ricostruisce il filo più recente dell'attore entro il TTL (per la ripresa post-riavvio).

    Trova l'ultimo turno dell'attore entro la finestra, ne prende la sessione e restituisce
    gli ultimi ``cap`` turni di quella sessione in ordine cronologico, con la privacy
    applicata.
    """
    if not actor:
        raise ValueError("actor obbligatorio per la capsule (privacy multiutente)")
    ultimi = store.recent_turns(scope=scope, actor=actor, within_s=ttl_s, limit=200, now=now)
    ultimi = [t for t in ultimi if t.conversation_id != SESSIONE_RICORDI]
    if not ultimi:
        return Capsule(scope.value, actor, None, ())
    sid = ultimi[-1].conversation_id or None
    if sid:
        turni = store.recent_turns(scope=scope, session_id=sid, within_s=ttl_s, limit=cap, now=now)
    else:
        turni = store.recent_turns(scope=scope, actor=actor, within_s=ttl_s, limit=cap, now=now)
    capsule_turni = tuple(_filtra_per_attore(turni, actor))
    return Capsule(scope.value, actor, sid, capsule_turni)


_NESSUN_UTENTE = object()   # sentinella: nessun turno utente visto finora nella finestra


def _filtra_per_attore(turni, actor):
    """Privacy per adiacenza conversazionale (isolamento utente E assistente).

    Scorre i turni in ordine cronologico tenendo l'attore dell'ultimo turno utente visto.
    - turno utente: entra se è dell'attore richiedente (o senza attore noto);
    - turno assistente: entra se risponde all'attore richiedente, cioè se l'ultimo turno
      utente che lo precede è suo. Un'assistente senza turno utente precedente nella
      finestra viene esclusa (prudenza: non attribuibile all'attore).
    """
    risponde_a, testimone = _NESSUN_UTENTE, True
    for t in turni:
        if t.role == "user":
            risponde_a, testimone = t.actor, t.trusted
            if t.actor in (actor, None):
                yield CapsuleTurn(role=t.role, actor=t.actor, text=t.raw_text, turn_ref=t.ref,
                                  quando=t.observed_at, testimone=testimone)
        else:  # assistente: isolamento per adiacenza, non per il suo campo actor
            if risponde_a in (actor, None):   # la sentinella non è in (actor, None) -> esclusa
                yield CapsuleTurn(role=t.role, actor=t.actor, text=t.raw_text, turn_ref=t.ref,
                                  quando=t.observed_at, testimone=testimone)
