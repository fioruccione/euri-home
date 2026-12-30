"""Analisi deterministiche per il resoconto giornaliero (F3).

Ogni analisi legge solo dall'archivio, attraverso un registro che annota tutto cio'
che e' stato letto (per l'hash degli ingressi), e restituisce ``Quantity`` con la
natura del valore e le tre valutazioni (fonte, calcolo, interpretazione).

Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import datetime as _dt
import math
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from euri_core import periodi, temporale
from euri_core.fusi import iana
from euri_core.measure import Quantity, make_quantity
from euri_core.quality import Sample, check_values
from euri_core.scope import Scope

from ..catalog import Catalog, Entity
from ..store_series import SeriesStore

HOUR = 3600.0


@dataclass(frozen=True)
class Window:
    day: _dt.date
    start: float
    end: float
    tz: ZoneInfo

    @property
    def hours(self) -> int:
        """23, 24 o 25: i giorni del cambio d'ora sono diversi e vanno contati giusti."""
        return round((self.end - self.start) / HOUR)

    def local(self, ts: float) -> str:
        return _dt.datetime.fromtimestamp(ts, self.tz).strftime("%H:%M")


def day_window(day: _dt.date, tz_name: str) -> Window:
    tz = ZoneInfo(tz_name)
    start = _dt.datetime(day.year, day.month, day.day, tzinfo=tz)
    nxt = day + _dt.timedelta(days=1)
    end = _dt.datetime(nxt.year, nxt.month, nxt.day, tzinfo=tz)
    return Window(day, start.timestamp(), end.timestamp(), tz)


def contesto_a(now_ts: float, tz_name: str) -> temporale.Contesto:
    return temporale.contesto(temporale.da_epoch(now_ts), iana(tz_name))


MAX_GIORNI = 400           # oltre, "ultimi N" non si calcola: lo si dice, non si accorcia
_LUNGHI = {"ULTIMI_GIORNI": 1, "ULTIME_SETTIMANE": 7, "ULTIMI_MESI": 30, "GIORNI_COMPLETI": 1, "SETTIMANE_COMPLETE": 7, "MESI_COMPLETI": 30, "ULTIME_ORE": 1 / 24}


def entro_limite(p):
    """Il periodo, o ``Irrisolto`` se e' oltre quello che queste analisi calcolano."""
    if isinstance(p, periodi.Periodo) and p.n * _LUNGHI.get(p.chiave, 0) > MAX_GIORNI:
        return periodi.Irrisolto("OLTRE_LIMITE", MAX_GIORNI)
    return p


def in_giorni(p, now_ts: float, tz_name: str):
    """(primo giorno, ultimo giorno intero, c'e' anche oggi) secondo la tabella comune, oppure ``Irrisolto``."""
    p = entro_limite(p)
    if isinstance(p, periodi.Irrisolto):
        return p
    if p.chiave == "ULTIME_ORE":           # queste analisi vanno a giorni: un periodo a ore non si arrotonda di nascosto
        return periodi.Irrisolto("NON_SUPPORTATO")
    c = contesto_a(now_ts, tz_name); r = periodi.risolvi(c, p)
    if r["stato"] == "FUTURO":             # chi chiama lo riconosce perche' comincia dopo oggi
        g = temporale.data_locale(r["inizio"], c.zona)
        return g, g, False
    return periodi.giorni(c, r) if r["stato"] == "OK" else periodi.Irrisolto("INESISTENTE")


class Reader:
    """Accesso in lettura all'archivio che registra ogni risultato (riproducibilita')."""

    def __init__(self, series: SeriesStore, catalog: Catalog, scope: Scope):
        self.series, self.catalog, self.scope = series, catalog, scope
        self.log: list = []

    def _rec(self, key, value):
        self.log.append([key, value])
        return value

    def raw(self, ent: Entity, w: Window) -> list[Sample]:
        out = self.series.raw(ent.id, w.start, w.end, scope=self.scope)
        self._rec(["raw", ent.id], [[s.ts, s.value] for s in out])
        return out

    def hourly(self, ent: Entity, w: Window) -> list[tuple]:
        return self._rec(["hourly", ent.id],
                         [list(r) for r in self.series.hourly(ent.id, w.start, w.end,
                                                              scope=self.scope)])

    def attrs(self, ent: Entity, attribute: str, w: Window) -> list[tuple]:
        return self._rec(["attr", ent.id, attribute],
                         [list(r) for r in self.series.attrs(ent.id, attribute, w.start, w.end,
                                                             scope=self.scope)])

    def changes(self, w: Window):
        out = self.series.changes(w.start, w.end, scope=self.scope)
        self._rec(["changes"], [[c.entity_id, c.ts, c.origin, c.what] for c in out])
        return out

    def readings(self, meter: str):
        out = self.series.readings(meter, scope=self.scope)
        self._rec(["readings", meter], [[r.id, r.ts, r.value, r.status] for r in out])
        return out

    def runs(self, w: Window):
        out = self.series.runs(w.start, w.end, scope=self.scope)
        return self._rec(["runs"], [list(r) for r in out])

    def checkpoint(self, stream: str, ent: Entity, w: Window) -> float | None:
        """Fin dove e' acquisita l'entita', ma mai oltre la fine della finestra: per una
        giornata chiusa il checkpoint che avanza non deve cambiare gli ingressi (e quindi
        l'hash) del resoconto."""
        cp = self.series.checkpoint(stream, ent.id, scope=self.scope)
        return self._rec(["cp", stream, ent.id], None if cp is None else min(cp, w.end))


# ------------------------------------------------------------------- aiuti


def change_total(rd: Reader, ent: Entity, w: Window, name: str) -> Quantity:
    """Somma delle variazioni orarie di un contatore (calcolate da HA, che gestisce gli
    azzeramenti). La copertura e' la quota di ore presenti."""
    rows = rd.hourly(ent, w)
    vals = [r[6] for r in rows if r[6] is not None]
    flags = []
    neg = [v for v in vals if v < 0]
    if neg:
        flags.append(f"variazioni_negative:{len(neg)}")
    if ent.max_rate_per_h is not None:
        big = [v for v in vals if v > ent.max_rate_per_h]
        if big:
            flags.append(f"salto_escluso:{len(big)}")
            vals = [v for v in vals if v <= ent.max_rate_per_h]
    cov = len(rows) / w.hours if w.hours else 0.0
    value = math.fsum(v for v in vals if v >= 0) if rows else None
    return make_quantity(name, value, ent.canonical_unit, ent.kind, declared=ent.reliability,
                         coverage=min(cov, 1.0) if rows else None, sources=(ent.source_id,),
                         method="somma delle variazioni orarie del contatore (statistiche HA)",
                         flags=tuple(flags))


def hourly_range(rd: Reader, ent: Entity, w: Window) -> dict:
    rows = rd.hourly(ent, w)
    means = [r[1] for r in rows if r[1] is not None]
    mins = [r[2] for r in rows if r[2] is not None]
    maxs = [r[3] for r in rows if r[3] is not None]
    anomalies = check_values([Sample(r[0], r[1]) for r in rows if r[1] is not None],
                             lo=ent.bounds[0] if ent.bounds else None,
                             hi=ent.bounds[1] if ent.bounds else None, max_step=ent.max_step,
                             stuck_after=stuck_after(ent))
    return {
        "min": min(mins) if mins else None, "max": max(maxs) if maxs else None,
        "mean": math.fsum(means) / len(means) if means else None,
        "coverage": len(rows) / w.hours if w.hours else 0.0, "flags": anomalies.flags,
        "n": len(rows), "last_mean": means[-1] if means else None,
    }


def stuck_after(ent: Entity) -> int | None:
    """Temperature e umidita' non restano identiche per 12 ore di medie: sensore fermo."""
    return 12 if ent.quantity in ("temperature", "humidity") else None


def positive(samples: list[Sample]) -> list[Sample]:
    return [Sample(s.ts, None if s.value is None else max(0.0, s.value)) for s in samples]
