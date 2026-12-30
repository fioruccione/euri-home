"""Climatizzatore (pompa di calore aria-aria): energia, ore di funzionamento, cicli."""
from __future__ import annotations

import math

from euri_core.measure import make_quantity
from euri_core.quality import count_cycles, integrate_power, time_above

from . import Reader, Window, change_total


def analyse(rd: Reader, w: Window) -> dict:
    cat, st = rd.catalog, rd.catalog.settings
    out: dict = {"quantities": [], "notes": [], "facts": {}}
    p = cat.by_role("clima_potenza")
    if p is None:
        return out
    thr = float(st["ac_on_threshold_w"])
    raw = rd.raw(p, w)
    if raw:
        integ = integrate_power(raw, w.start, w.end, max_hold=p.max_hold_s)
        out["quantities"].append(make_quantity(
            "Energia del climatizzatore", integ.value, "kWh", "calculated",
            declared=p.reliability, coverage=integ.coverage, sources=(p.source_id,),
            method="integrale della potenza (campioni grezzi)", flags=integ.flags))
        on_s = time_above(raw, w.start, w.end, thr, max_hold=p.max_hold_s)
        out["facts"]["ore_acceso"] = on_s / 3600.0
        out["facts"]["cicli"] = count_cycles(raw, w.start, w.end, thr,
                                             min_off_s=float(st["ac_min_off_s"]),
                                             max_hold=p.max_hold_s)
        ons = [s for s in raw if s.value is not None and s.value > thr and w.start <= s.ts < w.end]
        if ons:
            out["facts"]["prima_accensione"] = w.local(ons[0].ts)
            out["facts"]["ultimo_funzionamento"] = w.local(ons[-1].ts)
    else:
        rows = rd.hourly(p, w)
        means = [r[1] for r in rows if r[1] is not None]
        if means:
            out["quantities"].append(make_quantity(
                "Energia del climatizzatore", math.fsum(means) / 1000.0, "kWh", "calculated",
                declared=p.reliability, coverage=len(rows) / w.hours, sources=(p.source_id,),
                method="somma delle medie orarie (campioni grezzi non piu' conservati)",
                flags=("approssimato",)))
            out["notes"].append("Ore di funzionamento e cicli non calcolabili senza campioni "
                                "grezzi.")
    presa = cat.by_role("clima_energia_presa")
    if presa:
        q = change_total(rd, presa, w, "Energia del climatizzatore (contatore della presa)")
        out["quantities"].append(q)
    return out
