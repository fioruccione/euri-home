"""Schema, caricamento e validazione dei casi del LongMemEval casalingo.

Nessuna dipendenza esterna: stdlib. Un caso descrive una scena (setup), un eventuale
riavvio, una domanda e l'esito atteso, con etichette di evidenza (i turn di riferimento)
che permettono di misurare il recall separatamente dalla correttezza.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import pathlib

CATEGORIE = {
    "persistenza", "multi_sessione", "privacy_negativa",
    "recall", "astensione", "aggiornamento", "temporale",
}
TIPI_ATTESO = {"recall", "astensione", "aggiornamento"}
RUOLI = {"user", "assistant"}


@dataclass(frozen=True)
class TurnoSetup:
    attore: str
    ruolo: str
    testo: str
    ts: float | None = None          # epoch; se manca, assegnato in sequenza dal runner
    etichetta: str | None = None     # nome simbolico per riferirsi a questo turno nell'evidenza

    def __post_init__(self) -> None:
        if self.ruolo not in RUOLI:
            raise ValueError(f"ruolo non valido: {self.ruolo!r}")
        if not self.attore or not self.testo:
            raise ValueError("attore e testo sono obbligatori")


@dataclass(frozen=True)
class Domanda:
    attore: str
    testo: str


@dataclass(frozen=True)
class Atteso:
    tipo: str                               # recall | astensione | aggiornamento
    evidenza: tuple[str, ...] = ()          # etichette dei TurnoSetup che sono l'evidenza
    contiene: tuple[str, ...] = ()          # sottostringhe che la risposta DEVE contenere
    non_contiene: tuple[str, ...] = ()      # sottostringhe che la risposta NON deve contenere

    def __post_init__(self) -> None:
        if self.tipo not in TIPI_ATTESO:
            raise ValueError(f"tipo atteso non valido: {self.tipo!r}")
        if self.tipo == "astensione" and self.evidenza:
            raise ValueError("un caso di astensione non deve avere evidenza in memoria")


@dataclass(frozen=True)
class Caso:
    id: str
    categoria: str
    setup: tuple[TurnoSetup, ...]
    domanda: Domanda
    atteso: Atteso
    riavvio: bool = False
    note: str = ""

    def __post_init__(self) -> None:
        if self.categoria not in CATEGORIE:
            raise ValueError(f"categoria non valida: {self.categoria!r}")
        etichette = {t.etichetta for t in self.setup if t.etichetta}
        mancanti = set(self.atteso.evidenza) - etichette
        if mancanti:
            raise ValueError(f"{self.id}: evidenza verso turni inesistenti: {sorted(mancanti)}")


def _caso_da_dict(d: dict) -> Caso:
    setup = tuple(TurnoSetup(**t) for t in d.get("setup", []))
    dom = Domanda(**d["domanda"])
    att = Atteso(
        tipo=d["atteso"]["tipo"],
        evidenza=tuple(d["atteso"].get("evidenza", [])),
        contiene=tuple(d["atteso"].get("contiene", [])),
        non_contiene=tuple(d["atteso"].get("non_contiene", [])),
    )
    return Caso(
        id=d["id"], categoria=d["categoria"], setup=setup, domanda=dom, atteso=att,
        riavvio=bool(d.get("riavvio", False)), note=d.get("note", ""),
    )


def carica(path: str | pathlib.Path) -> list[Caso]:
    """Carica e valida un file JSONL di casi."""
    p = pathlib.Path(path)
    casi: list[Caso] = []
    visti: set[str] = set()
    for n, riga in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
        riga = riga.strip()
        if not riga or riga.startswith("#"):
            continue
        try:
            caso = _caso_da_dict(json.loads(riga))
        except Exception as e:
            raise ValueError(f"{p.name}:{n}: {e}") from e
        if caso.id in visti:
            raise ValueError(f"{p.name}:{n}: id duplicato {caso.id!r}")
        visti.add(caso.id)
        casi.append(caso)
    return casi
