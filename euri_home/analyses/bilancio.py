"""Bilancio di una notte o di una sera: che cosa dicono i dati di casa, con gli orari e il confronto con le altre notti.

Il diario ragiona a giorni interi e si ferma a ieri; una notte sta a cavallo di due giorni. Qui la finestra, i conti e il
confronto sono del codice; il modello racconta. Un consumo dice quando la casa era attiva, mai chi c'era o che cosa faceva.

Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import datetime as _dt
import re
import statistics
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from euri_core import periodi
from euri_core.periodi import Irrisolto

from . import HOUR, Reader, Window, contesto_a
from . import consumi as cs, diario as dr, intenti as it
from .series_query import ROME

G = _dt.timedelta
NOTTE, SERA = {"stanotte", "notte", "nottata"}, {"stasera", "sera", "serata"}
#: orari locali: la notte comincia la sera prima, perche' e' li' che si vede se la casa e' rimasta sveglia
ORARI = {"notte": ("19:00", "07:00"), "sera": ("19:00", "24:00")}
_FESTE = {"capodanno": (12, 31), "vigilia": (12, 24)}
_IN_GENERALE = {"ogni", "sempre", "solito", "notti", "sere", "mattina", "pomeriggio"}
PRECEDENTI, MINIMO_PRECEDENTI = 14, 7
#: differenza sotto la quale una notte e' come le altre
SCARTO = {cs.CASA_TOT: 1.5, "gas": 0.7, "clima": 0.7}


@dataclass(frozen=True)
class RichiestaBilancio:
    tipo: str                    # "notte" | "sera"
    giorno: _dt.date             # il giorno in cui comincia
    sicura: bool                 # False: se chieda davvero i fatti di casa lo dice il modello
    regola: str = "bilancio"


def _finestra(tipo, giorno, tz_name):
    da, a = ORARI[tipo]
    dopo = giorno + G(days=1)
    i, f = periodi.fascia(contesto_a(_dt.datetime(giorno.year, giorno.month, giorno.day, 12, tzinfo=ZoneInfo(tz_name)).timestamp(), tz_name),
                          giorno, da, dopo, "00:00" if a == "24:00" else a)
    return i / 1e6, f / 1e6


def _giorno(tipo, pp, low, now_ts, tz_name):
    """Il giorno in cui comincia la notte o la sera di cui si parla; None se non e' una sola o deve ancora venire."""
    ora = _dt.datetime.fromtimestamp(now_ts, ZoneInfo(tz_name))
    oggi, ieri = ora.date(), ora.date() - G(days=1)
    for festa, (m, g) in _FESTE.items():
        if festa in pp:
            d = _dt.date(oggi.year, m, g)
            return d if d < oggi else d.replace(year=oggi.year - 1)
    p = dr._periodo(low, now_ts, tz_name)
    if isinstance(p, Irrisolto):
        return None
    if p is not None and not (p[0] == ieri and p[1] in (ieri, oggi) or p[0] == p[1] == oggi):
        return p[0] if p[0] == p[1] < oggi else None          # "la notte del 24"; un periodo di piu' giorni non e' una notte
    if tipo == "sera":
        if "stasera" in pp or p is not None and p[0] == oggi:
            return oggi if ora.hour >= 19 else None
        return ieri if p is not None or ora.hour < 19 else oggi
    if ora.hour < 7 and (p is not None or "scorsa" in pp or "passata" in pp):
        return ieri - G(days=1)                                # alle due di notte "la scorsa notte" e' quella prima
    return None if ora.hour >= 19 and "stanotte" in pp else ieri


def riconosci(testo, now_ts, tz_name=ROME):
    low = " ".join((testo or "").lower().replace("’", "'").split())
    pp = it.parole(testo)
    insieme = set(pp)
    tipo = "notte" if insieme & NOTTE else "sera" if insieme & SERA else None
    if tipo is None or insieme & _IN_GENERALE or re.search(r"\b(?:buon\w*|di) (?:notte|sera|serata|nottata)\b", low) or cs._APPARECCHIO.search(low):
        return None
    letto = it.leggi(testo, set(dr._NOTE) | NOTTE | SERA | set(_FESTE))
    c = letto.concetti
    if not letto.domanda or c & {"NARRA", "FUORI"}:
        return None
    giorno = _giorno(tipo, insieme, low, now_ts, tz_name)
    if giorno is None or giorno < dr.INIZIO:
        return None
    eventi = any(re.search(r"\b(?:%s)" % "|".join(e["parole"]), low) for e in dr.EVENTI)
    casa = "CASA" in c or not letto.ignote
    sicura = bool(eventi or cs.voci_nominate(low) and cs._QUANTITA.search(low)
                  or casa and c & {"ACCADERE", "DIARIO", "ATTENZIONE", "PROBLEMA", "NOTEVOLE"} or "CASA" in c and c & {"ANDARE", "RACCONTA"})
    return RichiestaBilancio(tipo, giorno, sicura)


# --------------------------------------------------------------------------- calcolo
def _ore(rd, ent, da, a, tz):
    """Le variazioni ora per ora da ``da``, finche' ci sono: si ferma al primo buco o a un salto impossibile."""
    per = {r[0]: r[6] for r in rd.hourly(ent, Window(_dt.datetime.fromtimestamp(da, tz).date(), da, a, tz))}
    out, t = [], da
    while t < a:
        v = per.get(t)
        if v is None or v < 0 or ent.max_rate_per_h is not None and v > ent.max_rate_per_h:
            break
        out.append(v); t += HOUR
    return out


def _voce(rd, catalog, voce, da, a, tz):
    if voce != cs.CASA_TOT:
        e = catalog.by_role(cs.VOCI[voce].ruolo)
        return _ore(rd, e, da, a, tz) if e else []
    tt = cs.termini(); ee = [catalog.by_role(cs.VOCI[k].ruolo) for k in tt]
    return [max(0.0, sum(cs._SEGNI[k] * v for k, v in zip(tt, vv))) for vv in zip(*(_ore(rd, e, da, a, tz) for e in ee))] if all(ee) else []


def _attive(ore, prima):
    """Tratti di ore in cui il consumo era ben sopra quello che di solito c'e' alla stessa ora: [(inizio, fine)] in posizioni."""
    out = []
    for i, v in enumerate(ore):
        tipico = statistics.median(p[i] for p in prima)
        if v - tipico >= 0.4 and v >= 1.4 * tipico:
            if out and out[-1][1] == i:
                out[-1][1] = i + 1
            else:
                out.append([i, i + 1])
    return out


def esegui(series, catalog, scope, r, now_ts, tz_name=ROME):
    rd, tz = Reader(series, catalog, scope), ZoneInfo(tz_name)
    da, a = _finestra(r.tipo, r.giorno, tz_name)
    hm = lambda t: _dt.datetime.fromtimestamp(t, tz).strftime("%H:%M")
    mie = {v: _voce(rd, catalog, v, da, min(a, now_ts), tz) for v in SCARTO}
    n = len(mie[cs.CASA_TOT]) or max(map(len, mie.values()))
    fine = da + n * HOUR
    out = {"metrica": "diario", "tema": "bilancio", "tipo": r.tipo, "regola": r.regola, "da": r.giorno.isoformat(), "a": _dt.datetime.fromtimestamp(a, tz).date().isoformat(),
           "inizio": hm(da), "chiesto_fino": hm(a), "dati_fino": hm(fine) if n else None, "completo": fine >= a, "dati_dal": r.giorno.isoformat() if n else None,
           "voci": [], "fatti": [], "estremi": [], "eventi": [], "generato_da": "codice deterministico (nessun calcolo del modello)"}
    for v, ore in mie.items():
        if n < 2 or len(ore) < n:
            continue
        prima = []
        for k in range(1, PRECEDENTI + 1):
            i, f = _finestra(r.tipo, r.giorno - G(days=k), tz_name)
            p = _voce(rd, catalog, v, i, min(f, i + n * HOUR), tz)
            if len(p) == n:
                prima.append(p)
        tot = sum(ore[:n])
        x = {"voce": v, "nome": dr.NOMI[v], "unita": "m³" if v == "gas" else "kWh", "valore": tot, "precedenti": len(prima)}
        if len(prima) >= MINIMO_PRECEDENTI:
            somme = [sum(p) for p in prima]
            med = statistics.median(somme); diverso = abs(tot - med) >= max(SCARTO[v], 0.2 * med)
            x.update(tipico=med, minimo=min(somme), massimo=max(somme), esito="solito" if not diverso else
                     "massimo" if tot > max(somme) else "minimo" if tot < min(somme) else "alto" if tot > med else "basso")
            if v == cs.CASA_TOT:
                h = max(range(n), key=ore.__getitem__)
                x.update(punta={"da": hm(da + h * HOUR), "a": hm(da + (h + 1) * HOUR), "valore": ore[h], "tipico": statistics.median(p[h] for p in prima)},
                         attive=[(hm(da + i * HOUR), hm(da + f * HOUR)) for i, f in _attive(ore, prima)])
        out["voci"].append(x)
    e = catalog.by_role(dr.TEMP)
    tt = [x for x in rd.hourly(e, Window(r.giorno, da, min(a, now_ts), tz)) if x[2] is not None] if e else []
    if tt:
        x = min(tt, key=lambda y: y[2]); out["esterna"] = {"minima": x[2], "ora": hm(x[0])}
    cp = series.checkpoint("logbook", "*", scope=scope)
    limite = min(a, cp or 0, now_ts)
    if limite > da:
        out["eventi_fino"] = hm(limite)
        tutti = list(series.changes(0.0, limite, scope=scope))
        for e in dr.EVENTI:
            suoi = [c.ts for c in tutti if c.entity_id == e["entita"] and e.get("contiene", "") in c.what]
            if suoi and suoi[0] < limite:
                out["eventi"].append({"chiave": e["chiave"], "nome": e["nome"], "nota": e.get("nota"), "dal": _dt.datetime.fromtimestamp(suoi[0], tz).date().isoformat(),
                                      "ore": [hm(t) for t in suoi if t >= da], "n": sum(t >= da for t in suoi)})
    out["fatti"] = [x for x in out["voci"] if x.get("esito", "solito") != "solito"]
    return out


# --------------------------------------------------------------------------- testo per il modello
def _confronto(x, quali):
    if "esito" not in x:
        return "; non ci sono abbastanza %s precedenti per un confronto" % quali
    base = "nelle %d %s prima di solito %s, da %s a %s" % (x["precedenti"], quali, *(cs.num(x[k]) for k in ("tipico", "minimo", "massimo")))
    return ": %s (%s)" % ({"solito": "come al solito", "massimo": "il più alto rispetto a tutte le %d %s prima" % (x["precedenti"], quali), "alto": "più alto del solito, ma già visto",
                           "minimo": "il più basso rispetto a tutte le %d %s prima" % (x["precedenti"], quali), "basso": "più basso del solito, ma già visto"}[x["esito"]], base)


def rendi(d):
    notte = d["tipo"] == "notte"
    nome, quali = ("notte", "notti") if notte else ("sera", "sere")
    quando = "%s tra %s e %s" % (nome, cs._nome_giorno(d["da"]), cs._nome_giorno(d["a"])) if notte else "%s di %s" % (nome, cs._nome_giorno(d["da"]))
    righe = ["DATI STORICI DAL DIARIO DI CASA richiesti in questo messaggio, calcolati adesso dal codice sull'archivio.",
             "Bilancio della %s, dalle %s alle %s." % (quando, d["inizio"], d["chiesto_fino"])]
    if not d["voci"] and not d.get("eventi_fino"):
        return "\n".join(righe + ["Per queste ore in archivio non c'è ancora nulla: si aggiorna poche volte al giorno. Dillo: non vuol dire che sia andato tutto "
                                  "tranquillo, e non ricostruirlo da com'è la casa adesso."])
    if not d["completo"]:
        righe.append("ATTENZIONE: i consumi arrivano solo fino alle %s; di dopo non si sa ancora nulla, dillo." % d["dati_fino"] if d["voci"] else "I consumi di queste ore non ci sono ancora.")
    for x in d["voci"]:
        if x["voce"] == "clima" and x.get("esito") == "solito":
            continue                                           # un climatizzatore fermo come sempre non e' una notizia
        righe.append("- %s: %s %s%s." % (x["nome"], cs.num(x["valore"]), x["unita"], _confronto(x, quali)))
        if x.get("attive"):
            righe.append("- ore in cui la casa consumava ben più del solito: %s%s." % (
                ", ".join("dalle %s alle %s" % t for t in x["attive"]), "" if x["attive"][-1][1] == d["dati_fino"] else "; dopo, come le altre %s" % quali))
        if x.get("attive") and x.get("punta"):
            righe.append("- ora di punta: dalle {da} alle {a}, {v} kWh (di solito a quell'ora {t}).".format(
                da=x["punta"]["da"], a=x["punta"]["a"], v=cs.num(x["punta"]["valore"]), t=cs.num(x["punta"]["tipico"])))
    if d.get("esterna"):
        righe.append("- fuori: minima %s °C verso le %s (servizio meteo)." % (cs.num(d["esterna"]["minima"]), d["esterna"]["ora"]))
    for e in d["eventi"]:
        righe.append("- %s: %s%s.%s" % (e["nome"], dr._volte(e["n"]) if e["n"] else "nessuna volta", " alle " + ", ".join(e["ore"]) if 0 < e["n"] <= 6 else "",
                                       " Nota: %s." % e["nota"] if e["n"] and e.get("nota") else ""))
    if d["eventi"] and d["eventi_fino"] != d["chiesto_fino"]:
        righe.append("  (eventi registrati solo fino alle %s)" % d["eventi_fino"])
    righe.append("\nLimiti: il consumo dice quando la casa era attiva, non chi c'era né che cosa faceva; una temperatura stabile non dimostra che la casa fosse "
                 "tranquilla. Il gas è una stima. Che cosa significano questi numeri lo puoi ipotizzare, chiamandolo ipotesi: com'è andata davvero lo sa chi c'era.")
    return "\n".join(righe)
