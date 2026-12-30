"""Resoconto giornaliero deterministico, senza modello linguistico (F3).

Proprieta' verificate dai test:

- **deterministico**: dipende solo dai dati nell'archivio e dalla data; niente orologio,
  niente casualita', ordinamenti espliciti, formati numerici fissi;
- **riproducibile**: porta l'hash degli ingressi letti e l'hash del contenuto; rigenerato
  dagli stessi dati produce gli stessi byte, anche con fuso o lingua di sistema diversi;
- **indipendente dal modello**: nessuna chiamata a ``LLMClient``;
- **onesto sul linguaggio**: solo osservazioni; nessuna parola causale (§10).

Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
from dataclasses import dataclass

from euri_core.knowledge import check_report_language
from euri_core.measure import KIND_IT, Quantity
from euri_core.scope import Scope

from .analyses import Reader, day_window
from .analyses import data_quality, energy, gas, heat_pump, valves
from .catalog import Catalog
from .store_series import SeriesStore

REPORT_VERSION = "f3.2"
GIORNI = ("lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica")
MESI = ("gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto",
        "settembre", "ottobre", "novembre", "dicembre")
ORIGINE_IT = {"manuale": "una persona (app o pannello di HA)",
              "dispositivo": "fuori da HA: dal dispositivo, dalla sua app o da un suo timer",
              "sconosciuta": "origine non registrata da HA, trattata come manuale",
              "automazione": "automazione di HA", "euri": "Euri"}


@dataclass(frozen=True)
class DailyReport:
    day: str
    body: str
    data: str
    input_hash: str
    content_hash: str


def num(v: float | None, dec: int = 1) -> str:
    if v is None:
        return "n.d."
    s = f"{v:,.{dec}f}"
    return s.replace(",", " ").replace(".", ",").replace(" ", ".")


def pct(v: float | None) -> str:
    return "n.d." if v is None else f"{round(v * 100):d}%"


def _q_line(q: Quantity) -> str:
    a = q.assessment
    dec = 2 if q.unit in ("EUR",) else (1 if q.unit != "m³" else 2)
    if q.value is None:
        val = "dato non disponibile"
    else:
        val = ("almeno " if q.lower_bound and a.computation != "completo" else "") + \
              f"{num(q.value, dec)} {q.unit}"
    tail = f"{KIND_IT[q.kind]} · fonte {a.reliability} · calcolo {a.computation}"
    reasons = "; ".join(a.reasons)
    return f"- **{q.name}**: {val} — {tail}" + (f" ({reasons})" if reasons else "")


def _hours(h: float | None) -> str:
    if h is None:
        return "n.d."
    hh, mm = divmod(round(h * 60), 60)
    return f"{hh} h {mm:02d} min"


def build(series: SeriesStore, catalog: Catalog, day: _dt.date, *, scope: Scope) -> DailyReport:
    w = day_window(day, catalog.settings["timezone"])
    rd = Reader(series, catalog, scope)
    sec_e = energy.analyse(rd, w)
    sec_c = heat_pump.analyse(rd, w)
    sec_g = gas.analyse(rd, w)
    sec_v = valves.analyse(rd, w)
    sec_q = data_quality.analyse(rd, w)
    input_hash = hashlib.sha256(json.dumps(rd.log, sort_keys=True, ensure_ascii=False,
                                           separators=(",", ":")).encode()).hexdigest()

    L: list[str] = []
    title = f"{GIORNI[day.weekday()]} {day.day} {MESI[day.month - 1]} {day.year}"
    L += [f"# Resoconto della casa — {title}", "",
          f"*Versione {REPORT_VERSION}. Generato dal codice a partire dai dati di Home Assistant,"
          " senza modello linguistico.*",
          f"*Giorno di {w.hours} ore (ora di Roma). Ingressi: `{input_hash[:16]}`.*", "",
          "Ogni numero indica se è **misurato**, **stimato** o **calcolato**, quanto è "
          "attendibile la fonte e quanto è completo il calcolo. Sono osservazioni, non "
          "spiegazioni: nessun legame tra due cifre viene dato per dimostrato.", ""]

    if sec_q["incompleto"]:
        fino = sec_q["acquisito_fino"]
        L += [f"> **Giornata incompleta**: dati acquisiti " +
              (f"fino alle {fino} circa" if fino else "solo in parte") +
              f" ({len(sec_q['entita_incomplete'])} sensori). I totali sono parziali.",
              ""]
    L += ["## Energia elettrica", ""]
    L += [_q_line(q) for q in sec_e["quantities"]]
    f = sec_e["facts"]
    if "picco_w" in f:
        L.append(f"- Picco di potenza: {num(f['picco_w'], 0)} W alle {f['picco_ora']}")
    if "minuti_sopra_soglia" in f:
        L.append(f"- Tempo sopra {num(f['soglia_w'], 0)} W: "
                 f"{num(f['minuti_sopra_soglia'], 0)} min")
    if "anti_distacco" in f:
        ore = ", ".join(f["anti_distacco_ore"])
        L.append(f"- Interventi dell'anti-distacco: {f['anti_distacco']}"
                 + (f" (alle {ore})" if ore else ""))
    L += [f"- Nota: {n}" for n in sec_e["notes"]] + [""]

    L += ["## Climatizzatore", ""]
    L += [_q_line(q) for q in sec_c["quantities"]]
    f = sec_c["facts"]
    if "ore_acceso" in f:
        L.append(f"- Acceso (sopra {num(catalog.settings['ac_on_threshold_w'], 0)} W): "
                 f"{_hours(f['ore_acceso'])}, "
                 f"{f['cicli']} {'accensione' if f['cicli'] == 1 else 'accensioni'}")
    if "prima_accensione" in f:
        L.append(f"- In funzione dalle {f['prima_accensione']} alle {f['ultimo_funzionamento']}")
    L += [f"- Nota: {n}" for n in sec_c["notes"]] + [""]

    L += ["## Gas", ""]
    L += [_q_line(q) for q in sec_g["quantities"]]
    for r in sec_g["facts"]["letture"]:
        extra = f" — **sospetta**: {'; '.join(r['motivi'])}" if r["stato"] != "ok" else ""
        L.append(f"- Lettura del contatore alle {r['ora']}: {num(r['valore'], 3)} m³ "
                 f"(misurata){extra}")
    L += [f"- Nota: {n}" for n in sec_g["notes"]] + [""]

    L += ["## Valvole e termostato", ""]
    for v in sec_v["valves"]:
        parts = [f"setpoint a inizio giornata {num(v['setpoint_inizio'])} °C"]
        if v["cambi"]:
            parts.append("cambi: " + ", ".join(
                f"{o} → {num(t)} °C" + (" (automazione)" if who == "automazione" else "")
                for o, t, who in v["cambi"]))
        if v["disponibilita"] is not None and v["disponibilita"] < 0.99:
            parts.append(f"stato HA 'unknown' per il {pct(1 - v['disponibilita'])} del giorno "
                         "(setpoint e temperature comunque ricevuti)")
        if v["t_testa_min"] is not None:
            parts.append(f"temperatura sulla testa {num(v['t_testa_min'])}–"
                         f"{num(v['t_testa_max'])} °C (non attendibile per la stanza)")
        L.append(f"- `{v['id']}`: " + "; ".join(parts))
    L.append("")
    L += ["### Temperature e batterie", ""]
    for t in sec_v["temperatures"]:
        unit = t["unita"]
        rng = (f"min {num(t['min'])}, media {num(t['mean'])}, max {num(t['max'])} {unit}"
               if t["n"] else "nessun dato")
        warn = f" — **attenzione**: {', '.join(t['flags'])}" if t["flags"] else ""
        note = f" ({t['nota']})" if t["flags"] and t["nota"] else ""
        L.append(f"- `{t['id']}` ({KIND_IT[t['kind']]}): {rng}, "
                 f"ore coperte {pct(t['coverage'])}{warn}{note}")
    L.append("")

    L += ["## Interventi delle persone", "",
          "*Il controllo manuale ha sempre la precedenza: questi cambi sono rispettati e "
          "Euri non li annulla.*", ""]
    if sec_v["manual"]:
        L += [f"- {m['ora']} `{m['id']}`: {m['cosa']} — {ORIGINE_IT[m['origine']]}"
              for m in sec_v["manual"]]
    else:
        L.append("- Nessun intervento manuale registrato.")
    L.append("")

    L += ["## Qualità dei dati", ""]
    for e in sec_q["entities"]:
        if not e["problemi"]:
            continue
        cov = f", copertura {pct(e['copertura'])}" if "copertura" in e else ""
        ore = f", ore {e['ore']}" if "ore" in e else ""
        L.append(f"- `{e['id']}` ({KIND_IT[e['tipo']]}{cov}{ore}): {'; '.join(e['problemi'])}"
                 + (f" — {e['nota']}" if e.get("nota") else ""))
    ok = sum(1 for e in sec_q["entities"] if not e["problemi"])
    L.append(f"- Sensori senza problemi nel giorno: {ok} su {len(sec_q['entities'])}")
    runs = sec_q["runs"]
    if runs:
        L.append("- Acquisizioni nel giorno: " + ", ".join(f"{k} {v}" for k, v in sorted(runs.items())))
    L += [f"- Errore di acquisizione: {e}" for e in sec_q["run_errors"]]
    L.append("")

    body = "\n".join(L).rstrip() + "\n"
    problems = check_report_language(body, [])
    if problems:
        raise ValueError("resoconto con linguaggio non ammesso: " + "; ".join(problems))
    data = json.dumps({"versione": REPORT_VERSION, "giorno": day.isoformat(),
                       "energia": _jsonable(sec_e), "clima": _jsonable(sec_c),
                       "gas": _jsonable(sec_g), "valvole": _jsonable(sec_v),
                       "qualita": sec_q, "ingressi": input_hash},
                      sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    content_hash = hashlib.sha256((body + "\n" + data).encode()).hexdigest()
    return DailyReport(day.isoformat(), body, data, input_hash, content_hash)


def _jsonable(section: dict) -> dict:
    out = {}
    for k, v in section.items():
        if k == "quantities":
            out[k] = [{"nome": q.name, "valore": q.value, "unita": q.unit, "natura": q.kind,
                       "fonte": q.assessment.reliability, "calcolo": q.assessment.computation,
                       "interpretazione": q.assessment.interpretation,
                       "motivi": list(q.assessment.reasons), "metodo": q.method,
                       "fonti": list(q.sources), "segnali": list(q.flags),
                       "minimo": q.lower_bound} for q in v]
        else:
            out[k] = v
    return out


def build_and_save(series: SeriesStore, catalog: Catalog, day: _dt.date, *,
                   scope: Scope) -> DailyReport:
    rep = build(series, catalog, day, scope=scope)
    series.save_report(rep.day, REPORT_VERSION, rep.input_hash, rep.content_hash, rep.body,
                       rep.data, scope=scope)
    return rep
