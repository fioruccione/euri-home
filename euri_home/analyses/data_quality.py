"""Qualita' dei dati del giorno: copertura, buchi, anomalie, acquisizione, connessione."""
from __future__ import annotations

import json

from euri_core.quality import Sample, check_values, coverage

from . import Reader, Window, stuck_after

MIN_GAP_S = 1800.0


def analyse(rd: Reader, w: Window) -> dict:
    rows = []
    pending: list[tuple[str, float | None]] = []      # (entita', fin dove e' acquisita)
    for e in rd.catalog.entities:
        item = {"id": e.id, "ruolo": e.role, "tipo": e.kind, "problemi": []}
        lo, hi = (e.bounds if e.bounds else (None, None))
        if e.raw:
            raw = rd.raw(e, w)
            cp_raw = rd.checkpoint("raw", e, w)
            # in una giornata non conclusa si valuta solo la parte gia' acquisita
            until = min(w.end, cp_raw) if cp_raw and cp_raw > w.start else w.end
            cov = coverage(raw, w.start, until, max_hold=e.max_hold_s)
            item["copertura"] = cov.fraction
            gaps = [(a, b) for a, b in cov.gaps if b - a >= MIN_GAP_S]
            if gaps:
                item["problemi"].append("buchi: " + ", ".join(
                    f"{w.local(a)}–{w.local(b) if b < w.end else '24:00'}" for a, b in gaps[:3])
                    + (f" e altri {len(gaps) - 3}" if len(gaps) > 3 else ""))
            an = check_values([s for s in raw if w.start <= s.ts < w.end], lo=lo, hi=hi,
                              max_step=e.max_step)
            item["problemi"] += list(an.flags)
            if cp_raw is None or cp_raw < w.end:
                pending.append((e.id, cp_raw))
        if e.statistics:
            hr = rd.hourly(e, w)
            item["ore"] = f"{len(hr)}/{w.hours}"
            if "copertura" not in item:
                item["copertura"] = len(hr) / w.hours if w.hours else 0.0
            col = 1 if e.statistics == "measurement" else None
            if col is not None:
                an = check_values([Sample(r[0], r[col]) for r in hr if r[col] is not None],
                                  lo=lo, hi=hi, max_step=e.max_step, stuck_after=stuck_after(e))
                item["problemi"] += [f"{f} (medie orarie)" for f in an.flags]
            cp = rd.checkpoint("hourly", e, w)
            if cp is None or cp < w.end:
                pending.append((e.id, cp))
        if e.note and item["problemi"]:
            item["nota"] = e.note
        rows.append(item)
    runs = rd.runs(w)
    by_status: dict[str, int] = {}
    errors: list[str] = []
    for _id, _s, _e, status, detail in runs:
        by_status[status] = by_status.get(status, 0) + 1
        d = json.loads(detail or "{}")
        for k, v in sorted((d.get("errors") or {}).items()):
            errors.append(f"{k}: {v}")
    known = [cp for _, cp in pending if cp is not None and cp > w.start]
    return {"entities": rows, "runs": by_status, "run_errors": sorted(set(errors))[:10],
            "incompleto": bool(pending),
            "acquisito_fino": w.local(min(known)) if known else None,
            "entita_incomplete": sorted({eid for eid, _ in pending})}
