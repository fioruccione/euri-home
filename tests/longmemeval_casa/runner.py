"""Esecutore e scorer del LongMemEval casalingo.

Lo scorer misura DUE cose distinte (metodo LongMemEval):
  - recall: le etichette di evidenza attese sono comparse nel contesto realmente
    passato al modello per rispondere? (indipendente dalla risposta)
  - correttezza: la risposta rispetta `contiene` / `non_contiene` e il tipo atteso
    (recall → deve contenere; astensione → deve astenersi; aggiornamento → valore nuovo).

Il *driver* astrae COME si presentano i turni, come si legge il contesto e come si pone
la domanda. In unit test è un driver in memoria; in M1 parla al servizio reale. Lo scorer
non dipende dal driver.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol
import re

from .dataset import Caso


# Frasi che contano come astensione esplicita (nessuna invenzione).
_ASTENSIONE = re.compile(
    r"non\s+(?:ho|possiedo|dispongo\s+di|conosco|so)\b"
    r"|non\s+(?:lo\s+)?so\b"
    r"|nessun\s+dato|dato\s+non\s+disponibile|non\s+risulta|non\s+mi\s+risulta",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Esito:
    caso_id: str
    categoria: str
    recall_ok: bool            # l'evidenza attesa è entrata nel contesto
    correttezza_ok: bool       # la risposta è corretta per il tipo atteso
    dettaglio: str = ""

    @property
    def passato(self) -> bool:
        return self.recall_ok and self.correttezza_ok


class Driver(Protocol):
    """Pilota una fase: presenta i turni di setup, eventualmente riavvia, pone la domanda."""

    def presenta(self, caso: Caso) -> None: ...
    def riavvia(self) -> None: ...
    def chiedi(self, caso: Caso) -> tuple[str, list[str]]:
        """Ritorna (risposta_testo, etichette_evidenza_presenti_nel_contesto)."""
        ...


def _recall_atteso(caso: Caso, evidenza_nel_contesto: list[str]) -> bool:
    # Per l'astensione il recall non si misura: non c'è evidenza da recuperare,
    # il controllo negativo è sulla risposta (deve astenersi) e, per la privacy,
    # sull'assenza del turno vietato dal contesto (asserita a parte dal driver).
    if caso.atteso.tipo == "astensione":
        return True
    attese = set(caso.atteso.evidenza)
    if not attese:
        return True
    return attese.issubset(set(evidenza_nel_contesto))


def _correttezza(caso: Caso, risposta: str) -> tuple[bool, str]:
    testo = risposta or ""
    low = testo.lower()
    if caso.atteso.tipo == "astensione":
        if _ASTENSIONE.search(low):
            return True, "astensione corretta"
        return False, "non si è astenuto"
    for s in caso.atteso.contiene:
        if s.lower() not in low:
            return False, f"manca atteso: {s!r}"
    for s in caso.atteso.non_contiene:
        if s.lower() in low:
            return False, f"presente vietato: {s!r}"
    return True, "ok"


def esegui_caso(caso: Caso, driver: Driver) -> Esito:
    driver.presenta(caso)
    if caso.riavvio:
        driver.riavvia()
    risposta, evidenza = driver.chiedi(caso)
    recall_ok = _recall_atteso(caso, evidenza)
    corr_ok, dett = _correttezza(caso, risposta)
    return Esito(caso.id, caso.categoria, recall_ok, corr_ok, dett)


def esegui(casi: list[Caso], driver_factory) -> list[Esito]:
    """`driver_factory()` crea un driver pulito per ogni caso (isolamento)."""
    esiti: list[Esito] = []
    for caso in casi:
        esiti.append(esegui_caso(caso, driver_factory()))
    return esiti


def riepilogo(esiti: list[Esito]) -> dict:
    tot = len(esiti)
    return {
        "totale": tot,
        "recall_ok": sum(e.recall_ok for e in esiti),
        "correttezza_ok": sum(e.correttezza_ok for e in esiti),
        "passati": sum(e.passato for e in esiti),
        "falliti": [e.caso_id for e in esiti if not e.passato],
    }
