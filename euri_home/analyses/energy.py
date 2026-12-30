"""Energia elettrica: prelievo, immissione, fotovoltaico, picchi, anti-distacco."""
from __future__ import annotations

from euri_core.measure import make_quantity
from euri_core.quality import check_values, coverage, integrate_power, time_above

from . import Reader, Window, change_total, positive


def analyse(rd: Reader, w: Window) -> dict:
    cat, st = rd.catalog, rd.catalog.settings
    out: dict = {"quantities": [], "notes": [], "facts": {}}
    e_ent = cat.by_role("rete_energia")
    p_ent = cat.by_role("rete_potenza")
    if e_ent:
        q = change_total(rd, e_ent, w, "Prelievo dalla rete")
        out["quantities"].append(q)
        out["facts"]["prelievo_kwh"] = q.value
    if p_ent:
        raw = rd.raw(p_ent, w)
        if raw:
            integ = integrate_power(positive(raw), w.start, w.end, max_hold=p_ent.max_hold_s)
            anomalies = check_values(raw, lo=p_ent.bounds[0] if p_ent.bounds else None,
                                     hi=p_ent.bounds[1] if p_ent.bounds else None)
            qi = make_quantity("Prelievo ricalcolato dalla potenza", integ.value, "kWh",
                               "calculated", declared=p_ent.reliability, coverage=integ.coverage,
                               sources=(p_ent.source_id,),
                               method="integrale della potenza positiva, valore tenuto fino al "
                                      "cambio successivo", flags=integ.flags + anomalies.flags)
            out["quantities"].append(qi)
            measured = out["facts"].get("prelievo_kwh")
            if measured and qi.usable and qi.assessment.computation == "completo":
                diff = (qi.value - measured) / measured
                out["facts"]["scarto_controllo"] = diff
                if abs(diff) > 0.05:
                    out["notes"].append(
                        f"Il contatore e la potenza integrata differiscono del {abs(diff):.0%}: "
                        "uno dei due va controllato.")
            valid = [s for s in raw if s.value is not None and w.start <= s.ts < w.end]
            if valid:
                peak = max(valid, key=lambda s: (s.value, -s.ts))
                out["facts"]["picco_w"] = peak.value
                out["facts"]["picco_ora"] = w.local(peak.ts)
            thr = float(st["load_threshold_w"])
            out["facts"]["minuti_sopra_soglia"] = time_above(
                raw, w.start, w.end, thr, max_hold=p_ent.max_hold_s) / 60.0
            out["facts"]["soglia_w"] = thr
            out["facts"]["copertura_potenza"] = coverage(raw, w.start, w.end,
                                                         max_hold=p_ent.max_hold_s).fraction
    for role, name in (("rete_immessa", "Energia immessa in rete"),
                       ("fv_energia", "Produzione fotovoltaico")):
        ent = cat.by_role(role)
        if ent:
            out["quantities"].append(change_total(rd, ent, w, name))
    ad = cat.by_role("anti_distacco")
    if ad:
        n = [c for c in rd.changes(w) if c.entity_id == ad.id and c.what.startswith("avviata")]
        out["facts"]["anti_distacco"] = len(n)
        out["facts"]["anti_distacco_ore"] = [w.local(c.ts) for c in n]
    return out
