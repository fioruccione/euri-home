"""Valori con il loro grado di fiducia, su tre assi distinti (F3).

Su indicazione del 17/12/2026 si separano:

1. **attendibilita' della fonte**: chi o che cosa ha prodotto il dato. Anche una
   persona o uno strumento possono sbagliare: l'attendibilita' non e' certezza;
2. **certezza del calcolo**: quanto e' completo il risultato matematico (copertura,
   anomalie escluse). E' una proprieta' del conto, non della fonte;
3. **interpretazione**: la classe di conoscenza (§10). In F3 solo ``observation``:
   nessuna affermazione causale.

E la natura del valore: ``measured`` (letto da uno strumento), ``estimated`` (stima
da un modello, es. gas da tempo di accensione), ``calculated`` (ottenuto con un conto
da valori misurati, es. kWh integrando la potenza).

Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

ValueKind = Literal["measured", "estimated", "calculated"]
Reliability = Literal["alta", "media", "bassa"]
Computation = Literal["completo", "parziale", "insufficiente", "non_calcolabile"]

KIND_IT = {"measured": "misurato", "estimated": "stimato", "calculated": "calcolato"}

#: Soglie di copertura per la certezza del calcolo.
COMPLETE_AT = 0.98
PARTIAL_AT = 0.80


@dataclass(frozen=True)
class Assessment:
    reliability: Reliability
    computation: Computation
    interpretation: str = "observation"
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class Quantity:
    """Un numero del resoconto, mai separato da come e' stato ottenuto."""

    name: str
    value: float | None
    unit: str
    kind: ValueKind
    assessment: Assessment
    sources: tuple[str, ...] = ()
    method: str = ""
    flags: tuple[str, ...] = field(default_factory=tuple)
    lower_bound: bool = False          # copertura parziale: il vero valore e' >= di questo

    @property
    def usable(self) -> bool:
        return self.value is not None and self.assessment.computation in ("completo", "parziale")


def computation_from(coverage: float | None, flags: tuple[str, ...] = ()) -> Computation:
    if coverage is None:
        return "non_calcolabile"
    if coverage >= COMPLETE_AT and not any(f.startswith(("salto", "scala")) for f in flags):
        return "completo"
    if coverage >= PARTIAL_AT:
        return "parziale"
    return "insufficiente"


def reliability_from(kind: ValueKind, *, declared: Reliability, flags: tuple[str, ...] = ()
                     ) -> tuple[Reliability, tuple[str, ...]]:
    """Parte da quella dichiarata nel catalogo e la abbassa per stime e difetti osservati."""
    order = ["bassa", "media", "alta"]
    level = order.index(declared)
    reasons = []
    if kind == "estimated" and level > 1:
        level, _ = 1, reasons.append("valore stimato")
    serious = [f for f in flags if f.startswith(("scala_sospetta", "fuori_limiti", "salto"))]
    if serious:
        level = 0
        reasons.append("anomalie: " + ", ".join(serious))
    return order[level], tuple(reasons)


def make_quantity(name: str, value: float | None, unit: str, kind: ValueKind, *,
                  declared: Reliability, coverage: float | None, sources: tuple[str, ...],
                  method: str, flags: tuple[str, ...] = ()) -> Quantity:
    rel, reasons = reliability_from(kind, declared=declared, flags=flags)
    comp = computation_from(coverage, flags)
    if comp != "completo" and coverage is not None:
        reasons += (f"copertura {coverage:.0%}",)
    return Quantity(name, value, unit, kind, Assessment(rel, comp, "observation", reasons),
                    sources, method, flags,
                    lower_bound=(comp in ("parziale", "insufficiente") and kind != "estimated"))


# ---------------------------------------------------- letture fatte da persone


@dataclass(frozen=True)
class ReadingCheck:
    status: Literal["ok", "sospetta"]
    reasons: tuple[str, ...] = ()


def check_meter_reading(value: float, ts: float, previous: list[tuple[float, float]], *,
                        max_per_day: float, min_interval_s: float = 3600.0) -> ReadingCheck:
    """Una lettura del contatore scritta da una persona puo' essere sbagliata.

    ``previous``: letture accettate (ts, valore). Non si corregge niente: una lettura
    sospetta viene conservata con il motivo e non conferma nulla finche' non e' rivista.
    """
    reasons = []
    if value < 0:
        reasons.append("valore negativo")
    earlier = [p for p in previous if p[0] < ts]
    later = [p for p in previous if p[0] > ts]
    if earlier:
        t0, v0 = max(earlier)
        if value < v0:
            reasons.append(f"inferiore alla lettura precedente ({v0:g})")
        elif ts - t0 < min_interval_s and value != v0:
            reasons.append("troppo vicina alla precedente")
        else:
            days = max((ts - t0) / 86400.0, 1 / 24)
            if (value - v0) / days > max_per_day:
                reasons.append(f"consumo implausibile: {(value - v0) / days:.1f} al giorno")
    if later:
        t1, v1 = min(later)
        if value > v1:
            reasons.append(f"superiore alla lettura successiva ({v1:g})")
    return ReadingCheck("sospetta" if reasons else "ok", tuple(reasons))
