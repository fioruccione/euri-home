"""Qualita' dei dati dei sensori (F3): unita', mancanti, duplicati, anomalie, contatori.

Funzioni pure e deterministiche: ricevono campioni gia' letti e restituiscono valori
con la loro copertura e i loro difetti dichiarati. Niente orologio, niente I/O.
Nessun dato viene corretto in silenzio: ogni intervento lascia un ``flag``.

Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Sequence

# ------------------------------------------------------------------------ unita'

#: Fattore verso l'unita' canonica di ogni grandezza.
UNITS: dict[str, dict[str, float]] = {
    "power": {"W": 1.0, "kW": 1000.0, "MW": 1e6},
    "energy": {"Wh": 0.001, "kWh": 1.0, "MWh": 1000.0},
    "volume": {"m³": 1.0, "m3": 1.0, "L": 0.001, "l": 0.001},
    "flow": {"m³/h": 1.0, "m3/h": 1.0, "L/min": 0.06, "L/h": 0.001},
    "voltage": {"V": 1.0, "mV": 0.001},
    "current": {"A": 1.0, "mA": 0.001},
    "temperature": {"°C": 1.0},
    "humidity": {"%": 1.0},
    "battery": {"%": 1.0},
    "money": {"EUR": 1.0, "€": 1.0},
    "duration": {"s": 1.0, "min": 60.0, "h": 3600.0},
    "binary": {"": 1.0},
}
CANONICAL = {"power": "W", "energy": "kWh", "volume": "m³", "flow": "m³/h", "voltage": "V",
             "current": "A", "temperature": "°C", "humidity": "%", "battery": "%",
             "money": "EUR", "duration": "s", "binary": ""}


class UnitError(ValueError):
    """Unita' sconosciuta o incompatibile con la grandezza: il valore non si usa."""


def to_canonical(value: float, unit: str | None, quantity: str) -> float:
    """Converte nell'unita' canonica. Un'unita' inattesa e' un errore, mai un'ipotesi."""
    table = UNITS.get(quantity)
    if table is None:
        raise UnitError(f"grandezza sconosciuta: {quantity!r}")
    if quantity == "temperature" and unit in ("°F", "K"):
        return (value - 32.0) * 5.0 / 9.0 if unit == "°F" else value - 273.15
    factor = table.get(unit or "")
    if factor is None:
        raise UnitError(f"unita' {unit!r} non valida per {quantity}")
    return value * factor


# --------------------------------------------------------------------- campioni

UNAVAILABLE = ("unavailable", "unknown", "none", "", "nan")


@dataclass(frozen=True)
class Sample:
    """Un valore letto da HA. ``value`` e' None quando il sensore non era disponibile."""

    ts: float
    value: float | None


def parse_state(state: str | None, *, quantity: str = "") -> float | None:
    """Stato di HA -> numero. Stati non numerici o non finiti diventano None."""
    if state is None:
        return None
    s = str(state).strip().lower()
    if s in UNAVAILABLE:
        return None
    if quantity == "binary":
        return 1.0 if s in ("on", "true", "1") else 0.0 if s in ("off", "false", "0") else None
    try:
        v = float(s)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


@dataclass(frozen=True)
class Cleaned:
    samples: tuple[Sample, ...]
    duplicates: int = 0
    out_of_order: int = 0
    flags: tuple[str, ...] = ()


def dedupe(samples: Iterable[Sample]) -> Cleaned:
    """Ordina per tempo; a parita' di istante tiene l'ultimo arrivato (come il recorder)."""
    items = list(samples)
    out_of_order = sum(1 for a, b in zip(items, items[1:]) if b.ts < a.ts)
    by_ts: dict[float, Sample] = {}
    for s in items:
        by_ts[s.ts] = s
    dup = len(items) - len(by_ts)
    flags = []
    if dup:
        flags.append(f"duplicati:{dup}")
    if out_of_order:
        flags.append(f"fuori_ordine:{out_of_order}")
    return Cleaned(tuple(by_ts[k] for k in sorted(by_ts)), dup, out_of_order, tuple(flags))


# ------------------------------------------------------- copertura e mancanti

@dataclass(frozen=True)
class Coverage:
    covered_s: float
    window_s: float
    gaps: tuple[tuple[float, float], ...]

    @property
    def fraction(self) -> float:
        return 0.0 if self.window_s <= 0 else min(1.0, self.covered_s / self.window_s)


def _value_at_start(samples: Sequence[Sample], start: float) -> Sample | None:
    prev = None
    for s in samples:
        if s.ts > start:
            break
        prev = s
    return prev


def coverage(samples: Sequence[Sample], start: float, end: float, *, max_hold: float) -> Coverage:
    """Quanta parte della finestra ha un valore valido.

    HA registra solo i cambi: un valore resta valido fino al successivo, ma non oltre
    ``max_hold`` secondi (oltre, il sensore e' considerato muto). I periodi
    ``unavailable`` sono buchi.
    """
    pts = _segments(samples, start, end, max_hold)
    covered = sum(b - a for a, b, _ in pts)
    gaps, cursor = [], start
    for a, b, _ in pts:
        if a > cursor:
            gaps.append((cursor, a))
        cursor = max(cursor, b)
    if cursor < end:
        gaps.append((cursor, end))
    return Coverage(covered, end - start, tuple(gaps))


def _segments(samples: Sequence[Sample], start: float, end: float,
              max_hold: float) -> list[tuple[float, float, float]]:
    """Intervalli [a, b) con valore costante e valido, ritagliati sulla finestra."""
    seq = list(samples)
    first = _value_at_start(seq, start)
    inside = [s for s in seq if start < s.ts < end]
    pts = ([first] if first is not None else []) + inside
    out = []
    for i, s in enumerate(pts):
        if s.value is None:
            continue
        a = max(s.ts, start)
        nxt = pts[i + 1].ts if i + 1 < len(pts) else end
        b = min(nxt, s.ts + max_hold, end)
        if b > a:
            out.append((a, b, s.value))
    return out


# -------------------------------------------------------------- integrazione

@dataclass(frozen=True)
class Integral:
    value: float                  # nell'unita' dell'integrale (es. kWh)
    coverage: float               # frazione della finestra con dati validi
    flags: tuple[str, ...] = ()


def integrate_power(samples: Sequence[Sample], start: float, end: float, *,
                    max_hold: float) -> Integral:
    """Energia (kWh) da potenza (W): valore mantenuto fino al cambio successivo.

    Non riempie i buchi: l'energia dei periodi senza dati manca e la copertura lo dice.
    """
    segs = _segments(samples, start, end, max_hold)
    wh = math.fsum(v * (b - a) / 3600.0 for a, b, v in segs)
    cov = coverage(samples, start, end, max_hold=max_hold).fraction
    flags = ("copertura_parziale",) if cov < 0.95 else ()
    return Integral(wh / 1000.0, cov, flags)


def time_above(samples: Sequence[Sample], start: float, end: float, threshold: float, *,
               max_hold: float) -> float:
    """Secondi con valore sopra soglia (es. clima acceso: potenza > 50 W)."""
    return math.fsum(b - a for a, b, v in _segments(samples, start, end, max_hold) if v > threshold)


def count_cycles(samples: Sequence[Sample], start: float, end: float, threshold: float, *,
                 min_off_s: float, max_hold: float) -> int:
    """Accensioni: passaggi sopra soglia dopo almeno ``min_off_s`` sotto soglia (o all'inizio)."""
    cycles, on, off_since, seen_on = 0, None, start, False
    for a, b, v in _segments(samples, start, end, max_hold):
        now_on = v > threshold
        if now_on and on is not True:
            # la prima accensione del periodo conta sempre; le altre dopo una pausa vera
            if not seen_on or a - off_since >= min_off_s:
                cycles += 1
            seen_on = True
        if not now_on and on is not False:
            off_since = a
        on = now_on
    return cycles


# ------------------------------------------------------- contatori cumulativi

@dataclass(frozen=True)
class CounterDelta:
    value: float
    resets: int = 0
    decreases: int = 0
    jumps: int = 0
    flags: tuple[str, ...] = ()


def counter_delta(samples: Sequence[Sample], *, max_rate_per_h: float | None = None,
                  reset_ratio: float = 0.9) -> CounterDelta:
    """Consumo da un contatore cumulativo (``total_increasing``), alla maniera di HA.

    - calo oltre il 10% del valore precedente: azzeramento del contatore, si riparte da 0;
    - calo piccolo: disturbo di lettura, ignorato senza abbassare la base;
    - salto oltre ``max_rate_per_h`` per il tempo trascorso: anomalia, escluso dal conto.
    """
    vals = [s for s in samples if s.value is not None]
    total, base = 0.0, None
    resets = decreases = jumps = 0
    prev_ts = None
    for s in vals:
        v = s.value
        if base is None:
            base, prev_ts = v, s.ts
            continue
        if v < base:
            if v < base * reset_ratio:
                resets += 1
                delta = v                      # ripartito da zero
            else:
                decreases += 1
                continue                       # tiene la base: niente doppio conteggio
        else:
            delta = v - base
        hours = max((s.ts - prev_ts) / 3600.0, 1 / 3600.0)
        if max_rate_per_h is not None and delta > max_rate_per_h * hours:
            jumps += 1
        else:
            total += delta
        base, prev_ts = v, s.ts
    flags = tuple(f for f, n in (("azzeramento", resets), ("calo_ignorato", decreases),
                                 ("salto_escluso", jumps)) if n)
    return CounterDelta(total, resets, decreases, jumps, flags)


# ----------------------------------------------------------------- anomalie

@dataclass(frozen=True)
class Anomalies:
    out_of_bounds: int = 0
    step_spikes: int = 0
    scale_suspect: str | None = None      # es. "x10": il valore sembra in decimi
    flags: tuple[str, ...] = field(default_factory=tuple)


def check_values(samples: Sequence[Sample], *, lo: float | None = None, hi: float | None = None,
                 max_step: float | None = None, stuck_after: int | None = None) -> Anomalies:
    """Valori fuori dai limiti fisici, salti impossibili, sospetto errore di scala, e
    (con ``stuck_after``) un valore identico per troppe letture: sensore bloccato."""
    vals = [s.value for s in samples if s.value is not None]
    oob = sum(1 for v in vals if (lo is not None and v < lo) or (hi is not None and v > hi))
    spikes = 0
    if max_step is not None:
        spikes = sum(1 for a, b in zip(vals, vals[1:]) if abs(b - a) > max_step)
    scale = None
    if vals and lo is not None and hi is not None and oob == len(vals):
        med = sorted(vals)[len(vals) // 2]
        for k in (10, 100, 1000):
            if lo <= med / k <= hi:
                scale = f"x{k}"
                break
    flags = []
    if stuck_after is not None and len(vals) >= stuck_after and len(set(vals)) == 1:
        flags.append(f"valore_fermo:{vals[0]:g}")
    if oob:
        flags.append(f"fuori_limiti:{oob}")
    if spikes:
        flags.append(f"salti:{spikes}")
    if scale:
        flags.append(f"scala_sospetta:{scale}")
    return Anomalies(oob, spikes, scale, tuple(flags))


def freshness(last_seen: float | None, now: float, *, max_age_s: float) -> str:
    """``fresco`` / ``vecchio`` / ``mai_visto``: un valore non aggiornato non vale come attuale."""
    if last_seen is None:
        return "mai_visto"
    return "fresco" if now - last_seen <= max_age_s else "vecchio"
