"""Valvole e termostato: setpoint, interventi, disponibilita', batterie, temperature."""
from __future__ import annotations

import json
import re

from euri_core.precedence import MANUAL_LIKE
from euri_core.quality import coverage

from . import Reader, Window, hourly_range


def _num(v):
    try:
        return float(json.loads(v)) if v is not None else None
    except (ValueError, TypeError):
        return None


BURST_S = 120.0


def merge_bursts(points) -> list[tuple[float, float, str | None]]:
    """Piu' pressioni di fila (19 -> 18,5 -> 18 in pochi secondi) sono un solo intervento:
    resta l'ora del primo cambio e il valore finale. Una raffica si spezza quando cambia
    chi agisce (persona/automazione): un'automazione che annulla un cambio manuale un
    secondo dopo e' un fatto da mostrare, non da fondere.

    ``points``: (ts, valore, valore_prima[, chi])."""
    out: list[list] = []
    for p in points:
        t, v, before = p[0], p[1], p[2]
        who = p[3] if len(p) > 3 else None
        if out and t - out[-1][2] <= BURST_S and out[-1][4] == who:
            out[-1][1], out[-1][2] = v, t
        else:
            out.append([t, v, t, before, who])
    # una raffica che torna al valore di partenza non e' un cambio di setpoint
    return [(a, v, who) for a, v, _, before, who in out if v != before]


AUTOMATIC = frozenset({"automazione", "euri"})


def _who(origin: str | None) -> str:
    return "automazione" if origin in AUTOMATIC else "persona"


_SETPOINT = re.compile(r"^setpoint (\S+) -> (\S+)$")


OVERRIDE_S = 600.0


def _merge_manual(items: list[dict], automatic: list[tuple[float, str, float | None]] = (),
                  local=lambda t: "") -> list[dict]:
    """Raggruppa i cambi di setpoint ravvicinati sulla stessa entita' in un intervento, e
    segnala se un'automazione lo ha cambiato di nuovo entro 10 minuti."""
    out: list[dict] = []
    for m in items:
        sp = _SETPOINT.match(m["cosa"])
        m = {**m, "da": _num(sp.group(1)) if sp else None, "a": _num(sp.group(2)) if sp else None,
             "setpoint": bool(sp), "fine": m["ts"]}
        last = out[-1] if out else None
        if (last and m["setpoint"] and last["setpoint"] and last["id"] == m["id"]
                and m["ts"] - last["fine"] <= BURST_S):
            last["a"], last["fine"] = m["a"], m["ts"]
            continue
        out.append(m)
    result = []
    for m in out:
        cosa = m["cosa"]
        if m["setpoint"]:
            cosa = (f"setpoint {_it(m['da'])} → {_it(m['a'])} °C" if m["da"] != m["a"]
                    else f"setpoint toccato, valore invariato ({_it(m['a'])} °C)")
            after = [(t, v) for t, eid, v in automatic
                     if eid == m["id"] and m["fine"] < t <= m["fine"] + OVERRIDE_S]
            if after:
                first, final = after[0][0], after[0][1]
                for t, v in after:                 # la raffica dell'automazione, fino in fondo
                    if t - first > BURST_S:
                        break
                    final = v
                if final != m["a"]:
                    cosa += (f"; alle {local(first)} un'automazione lo ha riportato a"
                             f" {_it(final)} °C")
        result.append({"ora": m["ora"], "id": m["id"], "cosa": cosa, "origine": m["origine"]})
    return result


def _it(v):
    return "n.d." if v is None else f"{v:.1f}".replace(".", ",")


def analyse(rd: Reader, w: Window) -> dict:
    cat = rd.catalog
    out: dict = {"valves": [], "notes": [], "temperatures": [], "manual": [], "facts": {}}
    climates = [e for e in cat.entities if e.id.startswith("climate.")]
    all_changes = rd.changes(w)
    for e in climates:
        sp = rd.attrs(e, "temperature", w)
        at_start = _num(sp[0][1]) if sp and sp[0][0] <= w.start else None
        who_at = {round(c.ts, 3): c.origin for c in all_changes
                  if c.entity_id == e.id and c.what.startswith("setpoint")}
        changes, prev = [], at_start
        for t, v in sp:
            val = _num(v)
            if t > w.start and val is not None and val != prev:
                changes.append((t, val, prev, _who(who_at.get(round(t, 3)))))
            if val is not None:
                prev = val
        changes = [(w.local(t), v, who) for t, v, who in merge_bursts(changes)]
        cur = rd.attrs(e, "current_temperature", w)
        curv = [x for x in (_num(v) for _, v in cur) if x is not None]
        raw = rd.raw(e, w)
        avail = coverage(raw, w.start, w.end, max_hold=86400.0).fraction if raw else None
        out["valves"].append({
            "id": e.id, "ruolo": e.role, "setpoint_inizio": at_start, "cambi": changes,
            "t_testa_min": min(curv) if curv else None, "t_testa_max": max(curv) if curv else None,
            "disponibilita": avail, "nota": e.note,
        })
    for role in ("batteria_matrimoniale", "batteria_saverio", "batteria_corridoio",
                 "t_valvola_matrimoniale_2", "t_esterna", "t_sonda_cucina", "t_garage",
                 "t_termostato_esterna"):
        e = cat.by_role(role)
        if e is None:
            continue
        r = hourly_range(rd, e, w)
        out["temperatures"].append({"ruolo": role, "id": e.id, "unita": e.canonical_unit,
                                    "kind": e.kind, **r, "nota": e.note})
    tracked = {e.id for e in cat.entities if e.track_changes}
    manual = [{"ora": w.local(c.ts), "ts": c.ts, "id": c.entity_id, "cosa": c.what,
               "origine": c.origin}
              for c in all_changes if c.entity_id in tracked and c.origin in MANUAL_LIKE]
    automatic = []
    for c in all_changes:
        sp = _SETPOINT.match(c.what)
        if sp and c.origin in AUTOMATIC:
            automatic.append((c.ts, c.entity_id, _num(sp.group(2))))
    out["manual"] = _merge_manual(manual, automatic, w.local)
    return out
