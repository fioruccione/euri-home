"""Gas: consumo stimato, ore di caldaia stimate, letture del contatore (misure)."""
from __future__ import annotations

import dataclasses

from euri_core.measure import make_quantity
from euri_core.quality import coverage, time_above

from . import Reader, Window, change_total


def analyse(rd: Reader, w: Window) -> dict:
    cat, st = rd.catalog, rd.catalog.settings
    out: dict = {"quantities": [], "notes": [], "facts": {}}
    g = cat.by_role("gas_stimato")
    if g:
        q = change_total(rd, g, w, "Gas consumato (stima)")
        out["quantities"].append(q)
        price = st.get("gas_price_eur_m3")
        if price and q.value is not None:
            # stessa valutazione del consumo stimato: il prezzo non aggiunge certezza
            out["quantities"].append(dataclasses.replace(
                q, name="Costo del gas (stima)", value=q.value * float(price), unit="EUR",
                method=f"gas stimato x {price} EUR/m³ (prezzo nelle preferenze energia di HA)"))
    c = cat.by_role("caldaia_accesa")
    if c:
        raw = rd.raw(c, w)
        if raw:
            cov = coverage(raw, w.start, w.end, max_hold=c.max_hold_s).fraction
            hours = time_above(raw, w.start, w.end, 0.5, max_hold=c.max_hold_s) / 3600.0
            out["quantities"].append(make_quantity(
                "Caldaia accesa (stima)", hours, "h", "estimated", declared=c.reliability,
                coverage=cov, sources=(c.source_id,), method="tempo con stima 'accesa'"))
    readings = [r for r in rd.readings("gas")]
    day = [r for r in readings if w.start <= r.ts < w.end]
    out["facts"]["letture"] = [{"ora": w.local(r.ts), "valore": r.value, "stato": r.status,
                                "motivi": list(r.reasons)} for r in day]
    if g and not readings:
        out["notes"].append("Nessuna lettura del contatore del gas: il consumo resta una stima.")
    return out
