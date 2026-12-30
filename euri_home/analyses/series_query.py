"""Interrogazione temporale deterministica — strumento COMUNE, indipendente dal modello.

Risponde a domande storiche ("temperature delle camere negli ultimi 7 giorni", "com'è andato
il riscaldamento") con **aggregazioni deterministiche** sui dati già in archivio (SeriesStore),
senza che il modello produca né SQL né numeri. Il modello, al più, *narra* ciò che il codice
calcola.

Contratto STRUTTURATO (riusabile sia dal percorso A — pre-pass deterministico — sia dal futuro
percorso B — tool-calling del modello):

    richiesta = RichiestaSerie(metrica, zone, da, a, fasce)
    risposta  = esegui(series, catalog, scope, richiesta, tz)   # dict JSON-safe

Ogni numero porta la sua **natura**: `misura` (letto da uno strumento) o `deduzione` (calcolato
da misure, es. ore sopra il setpoint). La copertura dei dati è sempre esplicita. Per il
riscaldamento si riportano setpoint, superamento del target, richiesta di calore e fasce orarie,
MA non si giudica mai un riscaldamento "utile/inutile": non conosciamo le esigenze di quella
fascia. Sola lettura, nessuna scrittura, nessuna nuova dipendenza.

Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import dataclasses
import datetime as _dt
import json
import math
import re
from bisect import bisect_right
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from euri_core import periodi, temporale
from euri_core.lang_it.periodi import leggi
from euri_core.measure import Quantity, make_quantity

from . import HOUR, Reader, Window, contesto_a, entro_limite, hourly_range
from ..casa import CASA
from ..catalog import Catalog
from ..store_series import SeriesStore

ROME = "Europe/Rome"

# Fasce orarie deterministiche (ora locale) -------------------------------------
FASCE = (("notte", 0, 6), ("mattina", 6, 12), ("pomeriggio", 12, 18), ("sera", 18, 24))


def _fascia_di(ora: int) -> str:
    for nome, a, b in FASCE:
        if a <= ora < b:
            return nome
    return "notte"


# Mappa ambienti -> entità (ruoli del catalogo): viene da config/casa.json.
# temp: ("sensor", role) legge un sensore; ("climate_attr", role) legge current_temperature
#       (la temperatura "sulla testa" della valvola/termostato).
@dataclass(frozen=True)
class Zona:
    chiave: str
    nome: str
    temp: tuple          # ("sensor"|"climate_attr", ruolo)
    climate: str | None  # ruolo dell'entità climate (setpoint/hvac), se presente


ZONE = {k: Zona(k, z["nome"], tuple(z["temp"]), z.get("climate")) for k, z in CASA["zone"].items()}
#: alias linguistici -> chiavi zona
ALIAS = {a: tuple(chiavi) for a, chiavi in CASA["alias"].items()}


@dataclass(frozen=True)
class RichiestaSerie:
    metrica: str                 # "temperatura" | "riscaldamento"
    zone: tuple                  # chiavi di ZONE
    da: float
    a: float
    fasce: bool = False
    commento: bool = False       # l'utente racconta, non chiede: servono i dati, non un rapporto
    periodo: str = ""            # "notte" se il periodo e' una notte (22:30-6:30)
    corrente_da: float | None = None   # da dove comincia la giornata in corso, se è compresa: prima sono giorni interi
    irrisolto: periodi.Irrisolto | None = None   # periodo detto ma inutilizzabile: niente date e niente conti


# --------------------------------------------------------------------------- utilità
def _num(v):
    try:
        return float(json.loads(v)) if v is not None else None
    except (ValueError, TypeError):
        try:
            return float(v)
        except (ValueError, TypeError):
            return None


def _q_dict(q: Quantity) -> dict:
    """Serializza una Quantity col suo stato epistemico esplicito."""
    natura = "misura" if q.kind == "measured" else "deduzione"
    return {
        "nome": q.name, "valore": q.value, "unita": q.unit, "natura": natura, "tipo": q.kind,
        "copertura": None, "calcolo": q.assessment.computation,
        "affidabilita": q.assessment.reliability, "metodo": q.method,
        "note": list(q.assessment.reasons) + list(q.flags), "fonti": list(q.sources),
        "limite_inferiore": q.lower_bound,
    }


def _segmenti(punti, start, end):
    """Da una serie a gradini (ts, valore grezzo) ai segmenti (t0, t1, valore) che coprono
    [start, end]. Il valore prima di start è quello 'in vigore' all'inizio."""
    pts = [(float(t), v) for t, v in punti]
    v0 = None
    for t, v in pts:
        if t <= start:
            v0 = v
        else:
            break
    segs, cur_t, cur_v = [], start, v0
    for t, v in pts:
        if t <= start or t >= end:
            continue
        if v != cur_v:
            segs.append((cur_t, t, cur_v))
            cur_t, cur_v = t, v
    segs.append((cur_t, end, cur_v))
    return segs


def _valore_a(segs):
    """ts -> valore in vigore. I segmenti sono contigui e in ordine: su mesi di dati scorrerli a ogni ora costerebbe secondi."""
    inizi = [s[0] for s in segs]

    def leggi_a(ts):
        i = bisect_right(inizi, ts) - 1
        return segs[i][2] if i >= 0 and ts < segs[i][1] else None
    return leggi_a


def _griglia_oraria(segs, start, end):
    """Un valore per ciascuna ora di [start, end): quello 'in vigore' all'inizio dell'ora
    (campionamento di una serie a gradini). Al più una riga per ora -> i conteggi orari non
    possono superare le ore della finestra."""
    out, t, valore = [], float(start), _valore_a(segs)
    while t < end:
        out.append((t, valore(t)))
        t += HOUR
    return out


def _durata_stato(segs, predicato) -> float:
    return math.fsum((t1 - t0) for t0, t1, v in segs if v is not None and predicato(v))


def _copertura_segmenti(segs, start, end) -> float:
    tot = end - start
    noto = math.fsum((t1 - t0) for t0, t1, v in segs if v is not None)
    return (noto / tot) if tot > 0 else 0.0


def _ore_locali(ts, tz):
    return _dt.datetime.fromtimestamp(ts, tz)


def _finestra(da, a, tz_name):
    tz = ZoneInfo(tz_name)
    giorno = _dt.datetime.fromtimestamp(da, tz).date()
    return Window(giorno, float(da), float(a), tz)


# --------------------------------------------------------------------------- temperatura
def _entita_temp(cat: Catalog, zona: Zona):
    kind, ruolo = zona.temp
    if kind == "sensor":
        return cat.by_role(ruolo), "sensor"
    return cat.by_role(ruolo), "climate_attr"     # current_temperature come attributo


def _temp_zona(rd: Reader, cat: Catalog, zona: Zona, w: Window) -> dict:
    ent, modo = _entita_temp(cat, zona)
    if ent is None:
        return {"zona": zona.chiave, "nome": zona.nome, "disponibile": False,
                "motivo": "entità temperatura non in catalogo"}
    if modo == "sensor":
        rows = rd.hourly(ent, w)            # (start_ts, mean, min, max, ...)
        campioni = [(r[0], r[1], r[2], r[3]) for r in rows]
        unita = ent.canonical_unit
        prov = "sensore ambiente"
    else:
        # current_temperature (attributo della climate): campionata su griglia oraria, un
        # valore per ora -> niente conteggi gonfiati da cambi ravvicinati.
        segs = _segmenti([(t, _num(v)) for t, v in rd.attrs(ent, "current_temperature", w)],
                         w.start, w.end)
        campioni = [(h, v, v, v) for h, v in _griglia_oraria(segs, w.start, w.end)
                    if v is not None]
        unita = "°C"
        if "valvola" in zona.temp[1]:
            prov = "testa della valvola (vicino al radiatore; NON è la temperatura ambiente)"
        else:
            prov = "sonda del termostato (current_temperature)"
    return {"zona": zona.chiave, "nome": zona.nome, "disponibile": True, "unita": unita,
            "entita": ent.id, "_campioni": campioni, "_kind": ent.kind,
            "_declared": ent.reliability, "provenienza": prov}


def _aggrega_temp(campioni, unita, kind, declared, w: Window, sources, con_fasce):
    means = [c[1] for c in campioni if c[1] is not None]
    mins = [c[2] for c in campioni if c[2] is not None]
    maxs = [c[3] for c in campioni if c[3] is not None]
    cov = len(campioni) / w.hours if w.hours else 0.0
    media = make_quantity("media", math.fsum(means) / len(means) if means else None, unita, kind,
                          declared=declared, coverage=min(cov, 1.0), sources=sources,
                          method="media delle medie orarie")
    minimo = make_quantity("minimo", min(mins) if mins else None, unita, kind, declared=declared,
                           coverage=min(cov, 1.0), sources=sources, method="minimo orario")
    massimo = make_quantity("massimo", max(maxs) if maxs else None, unita, kind, declared=declared,
                            coverage=min(cov, 1.0), sources=sources, method="massimo orario")
    res = {"media": _q_dict(media), "minimo": _q_dict(minimo), "massimo": _q_dict(massimo),
           "copertura_ore": len(campioni), "ore_attese": w.hours,
           "copertura": round(min(cov, 1.0), 3)}
    if con_fasce:
        per_fascia = {}
        for nome, _, _ in FASCE:
            vals = [c[1] for c in campioni if c[1] is not None
                    and _fascia_di(_ore_locali(c[0], w.tz).hour) == nome]
            per_fascia[nome] = {"media": round(math.fsum(vals) / len(vals), 2) if vals else None,
                                "ore": len(vals), "natura": "misura" if kind == "measured" else "deduzione"}
        res["fasce"] = per_fascia
    return res


def serie_temperatura(rd: Reader, cat: Catalog, zone, w: Window, fasce: bool) -> list:
    out = []
    for zk in zone:
        zona = ZONE.get(zk)
        if zona is None:
            continue
        t = _temp_zona(rd, cat, zona, w)
        if not t.get("disponibile"):
            out.append(t)
            continue
        agg = _aggrega_temp(t["_campioni"], t["unita"], t["_kind"], t["_declared"], w,
                            (f"sensor:{t['entita']}",), fasce)
        out.append({"zona": zona.chiave, "nome": zona.nome, "entita": t["entita"],
                    "unita": t["unita"], "provenienza": t["provenienza"], **agg})
    return out


# --------------------------------------------------------------------------- riscaldamento
def analisi_riscaldamento(rd: Reader, cat: Catalog, zone, w: Window, fasce: bool) -> list:
    out = []
    for zk in zone:
        zona = ZONE.get(zk)
        if zona is None or zona.climate is None:
            out.append({"zona": zk, "nome": ZONE[zk].nome if zk in ZONE else zk,
                        "disponibile": False, "motivo": "nessuna entità di riscaldamento per la zona"})
            continue
        clim = cat.by_role(zona.climate)
        if clim is None:
            out.append({"zona": zk, "nome": zona.nome, "disponibile": False,
                        "motivo": "entità climate non in catalogo"})
            continue

        # --- setpoint (MISURA) ------------------------------------------------
        sp_pts = [(t, _num(v)) for t, v in rd.attrs(clim, "temperature", w)]
        sp_segs = _segmenti(sp_pts, w.start, w.end)
        sp_vals = [(t1 - t0, v) for t0, t1, v in sp_segs if v is not None]
        sp_cov = _copertura_segmenti(sp_segs, w.start, w.end)
        durata_nota = math.fsum(d for d, _ in sp_vals)
        setpoint_medio = (math.fsum(d * v for d, v in sp_vals) / durata_nota) if durata_nota else None
        setpoint_q = make_quantity("setpoint_medio", setpoint_medio, "°C", "measured",
                                   declared=clim.reliability, coverage=sp_cov,
                                   sources=(f"sensor:{clim.id}:temperature",),
                                   method="media del setpoint pesata sul tempo")
        cambi = sum(1 for i in range(1, len(sp_segs))
                    if sp_segs[i][2] is not None and sp_segs[i][2] != sp_segs[i - 1][2])

        # --- temperatura ambiente (MISURA) -----------------------------------
        t = _temp_zona(rd, cat, zona, w)
        temp_campioni = t.get("_campioni", []) if t.get("disponibile") else []
        temp_means = [(c[0], c[1]) for c in temp_campioni if c[1] is not None]

        # --- superamento target (DEDUZIONE: da temp vs setpoint, risoluzione oraria) --
        sopra = sotto = confronti = 0
        _sp_at = _valore_a(sp_segs)
        for ts, tv in temp_means:
            spv = _sp_at(ts)
            if spv is None:
                continue
            confronti += 1
            if tv > spv + 0.1:
                sopra += 1
            elif tv < spv - 0.1:
                sotto += 1
        cov_conf = (confronti / w.hours) if w.hours else 0.0
        sopra_q = make_quantity("ore_sopra_target", float(sopra), "h", "calculated",
                                declared="media", coverage=cov_conf, sources=(f"sensor:{clim.id}",),
                                method="ore con temperatura media oraria sopra il setpoint in vigore")
        sotto_q = make_quantity("ore_sotto_target", float(sotto), "h", "calculated",
                                declared="media", coverage=cov_conf, sources=(f"sensor:{clim.id}",),
                                method="ore con temperatura media oraria sotto il setpoint in vigore")

        # --- richiesta di calore --------------------------------------------
        # MISURA diretta solo se hvac_action è davvero presente E coperto a sufficienza;
        # altrimenti DEDUZIONE (chiamata stimata), dichiarando che la misura non c'è.
        def _chiamata_stimata(nota):
            chiamata = sum(1 for ts, tv in temp_means
                           if (_sp_at(ts) is not None and tv < _sp_at(ts) - 0.1))
            return make_quantity("ore_richiesta_calore_stimata", float(chiamata), "h",
                                 "calculated", declared="media", coverage=cov_conf,
                                 sources=(f"sensor:{clim.id}",),
                                 method="ore con setpoint sopra la temperatura (chiamata STIMATA: " + nota + ")")

        hv_cov = 0.0
        if "hvac_action" in set(clim.attributes):
            hv_rows = rd.attrs(clim, "hvac_action", w)
            entro = [r for r in hv_rows if r[0] >= w.start]      # campioni DENTRO la finestra
            hv_segs = _segmenti(hv_rows, w.start, w.end)
            hv_cov = _copertura_segmenti(hv_segs, w.start, w.end)
            # Misura valida solo se c'è attività registrata nella finestra: un solo valore
            # stantio precedente fa sembrare la copertura piena ma non è un dato vivo.
            # Un solo stato visto e mai cambiato non prova che l'attributo sia ancora registrato: sarebbe "0 ore [misura]".
            if len({r[1] for r in entro}) > 1 and hv_cov >= 0.5:
                ore_calore = _durata_stato(hv_segs, lambda v: str(v).strip('"') == "heating") / HOUR
                calore_q = make_quantity("ore_richiesta_calore", round(ore_calore, 2), "h",
                                         "measured", declared=clim.reliability, coverage=hv_cov,
                                         sources=(f"sensor:{clim.id}:hvac_action",),
                                         method="durata in stato hvac_action=heating (misura)")
            else:
                calore_q = _chiamata_stimata(
                    "hvac_action non registrato nel periodo, richiesta di calore non misurata")
        else:
            calore_q = _chiamata_stimata("la valvola non riporta hvac_action, non misurata")

        zona_res = {
            "zona": zona.chiave, "nome": zona.nome, "disponibile": True, "entita_clima": clim.id,
            "setpoint_medio": _q_dict(setpoint_q), "cambi_setpoint": cambi,
            "temperatura": (serie_temperatura(rd, cat, [zk], w, False)[0]
                            if t.get("disponibile") else {"disponibile": False}),
            "superamento_target": {"ore_sopra": _q_dict(sopra_q), "ore_sotto": _q_dict(sotto_q),
                                   "confronti": confronti},
            "richiesta_calore": _q_dict(calore_q),
            "copertura": {"setpoint": round(sp_cov, 3), "confronti_temp_setpoint": round(cov_conf, 3)},
            "avvertenza": ("Numeri grezzi: NON concludere che il riscaldamento sia inutile o "
                           "eccessivo senza conoscere le esigenze di quella fascia oraria."),
        }
        if fasce:
            per_fascia = {}
            for nome, ha, hb in FASCE:
                s = c = giu = 0
                tv_f, sp_f = [], []
                for ts, tv in temp_means:
                    if not (ha <= _ore_locali(ts, w.tz).hour < hb):
                        continue
                    spv = _sp_at(ts)
                    if spv is None:
                        continue
                    c += 1
                    tv_f.append(tv)
                    sp_f.append(spv)
                    if tv > spv + 0.1:
                        s += 1
                    elif tv < spv - 0.1:
                        giu += 1
                per_fascia[nome] = {
                    "ore_sopra_target": s, "ore_sotto_target": giu, "confronti": c,
                    "natura": "deduzione",
                    "temperatura_media": round(math.fsum(tv_f) / c, 2) if c else None,
                    "setpoint_medio": round(math.fsum(sp_f) / c, 2) if c else None}
            zona_res["fasce"] = per_fascia
        out.append(zona_res)
    return out


# --------------------------------------------------------------------------- dispatcher
def _acquisito_fino_a(series, catalog, scope, zone):
    """Fin dove arrivano in archivio gli attributi delle entità climate richieste. Oltre quel
    punto l'ultimo valore noto NON è una misura: senza questo limite una serie a gradini
    sembrerebbe coperta al 100% fino a adesso."""
    cps = []
    for zk in zone:
        z = ZONE.get(zk)
        ent = catalog.by_role(z.climate) if z and z.climate else None
        cp = series.checkpoint("raw", ent.id, scope=scope) if ent else None
        if cp is not None:
            cps.append(cp)
    return min(cps) if cps else None


def _prima_lettura(series, catalog, scope, z) -> float | None:
    """Da quando l'archivio ha letture per questa zona: prima non è successo «niente», non si sa."""
    ids = {e.id for e in (catalog.by_role(z.temp[1]), catalog.by_role(z.climate) if z.climate else None) if e is not None}
    primi = [series._conn.execute("SELECT min(%s) FROM %s WHERE entity_id = ? AND scope = ?" % (c, t), (i, scope.value)).fetchone()[0]
             for i in ids for c, t in (("start_ts", "samples_hourly"), ("ts", "attr_changes"))]
    return min((p for p in primi if p is not None), default=None)


def _senza_letture(z: dict) -> bool:
    cop = z.get("copertura")
    if isinstance(cop, dict):
        return not any(cop.values()) and not (z.get("temperatura") or {}).get("copertura")
    return not cop


def esegui(series: SeriesStore, catalog: Catalog, scope, richiesta: RichiestaSerie,
           tz_name: str = ROME) -> dict:
    limite = _acquisito_fino_a(series, catalog, scope, richiesta.zone)
    fine = richiesta.a if limite is None else min(richiesta.a, limite)
    vuoto = fine - richiesta.da < HOUR            # nessuna ora di dati nel periodo
    if vuoto:
        fine = richiesta.a
    w = _finestra(richiesta.da, fine, tz_name)
    rd = Reader(series, catalog, scope)
    giorni = round((fine - richiesta.da) / 86400.0, 2)
    interi = None
    if richiesta.corrente_da is not None and fine > richiesta.corrente_da:
        x, y = (_dt.datetime.fromtimestamp(t, w.tz).date() for t in (richiesta.da, richiesta.corrente_da))
        interi = (y - x).days
    base = {
        "metrica": richiesta.metrica,
        "intervallo": {"da": _dt.datetime.fromtimestamp(richiesta.da, w.tz).isoformat(),
                       "a": _dt.datetime.fromtimestamp(fine, w.tz).isoformat(),
                       "a_richiesta": _dt.datetime.fromtimestamp(richiesta.a, w.tz).isoformat(),
                       "dati_incompleti": richiesta.a - fine > 60,
                       "giorni": giorni, "ore": w.hours, "giorni_interi_piu_oggi": interi},
        "generato_da": "codice deterministico (nessun calcolo del modello)",
        "zone": richiesta.zone, "periodo": richiesta.periodo, "commento": richiesta.commento,
    }
    if vuoto:
        base["risultati"] = [{"zona": z, "nome": ZONE[z].nome, "disponibile": False,
                              "motivo": "le letture di questo periodo non sono ancora in archivio"}
                             for z in richiesta.zone if z in ZONE]
    elif richiesta.metrica == "temperatura":
        base["risultati"] = serie_temperatura(rd, catalog, richiesta.zone, w, richiesta.fasce)
    elif richiesta.metrica == "riscaldamento":
        base["risultati"] = analisi_riscaldamento(rd, catalog, richiesta.zone, w, richiesta.fasce)
    else:
        base["risultati"] = []
        base["errore"] = "metrica sconosciuta"
    for i, z in enumerate(base["risultati"]):
        if vuoto or not z.get("disponibile", True) or z["zona"] not in ZONE:
            continue
        primo = _prima_lettura(series, catalog, scope, ZONE[z["zona"]])
        dal = _dt.datetime.fromtimestamp(primo, w.tz).date().isoformat() if primo is not None else None
        if _senza_letture(z):                     # zero letture non sono zero ore di riscaldamento
            base["risultati"][i] = {"zona": z["zona"], "nome": z["nome"], "disponibile": False, "dati_dal": dal,
                                    "motivo": "nessuna lettura registrata in questo periodo"}
        elif primo is not None and primo > richiesta.da + HOUR:
            z["dati_dal"] = dal
    return base


# --------------------------------------------------------------------------- percorso A: riconoscimento
_RE_GIORNI = re.compile(r"ultim[ei]\s+(\d+)\s+giorn", re.IGNORECASE)
_RE_ORE = re.compile(r"ultim[ei]\s+(\d+)\s+or[ae]", re.IGNORECASE)
_RE_TEMP = re.compile(r"temperatur|quanti gradi|che caldo|che freddo", re.IGNORECASE)
_RE_RISC = re.compile(r"riscaldament|termosifon|calorifer|valvol|setpoint|termostat|"
                      r"richiesta di calore|quanto ha scaldato|caldaia", re.IGNORECASE)
_RE_STORIA = re.compile(r"ultim|settiman|giorni|ieri|storico|andament|statistic|"
                        r"negli ultimi|in questi", re.IGNORECASE)


#: "hai accesso allo storico?" chiede una capacità, non un'analisi
_RE_CAPACITA = re.compile(r"\b(hai|avresti|ha) (\w+ )?(accesso|a disposizione|lo storico)|"
                          r"\b(puoi|riesci a|sei in grado di) (\w+ )?(accedere|consultare)", re.IGNORECASE)
_RE_PERIODO = re.compile(r"ultim|settiman|\bieri\b|\d+\s*(giorn|or[ae])|in questi", re.IGNORECASE)


_RE_NOTTE = re.compile(r"\bstanotte\b|\bquesta notte\b|\b(la )?scorsa notte\b|\bnotte (scorsa|passata)\b|"
                       r"\bieri notte\b|\bdurante la notte\b|\bnottata\b", re.IGNORECASE)
_RE_NOTTE_PASSATA = re.compile(r"scorsa|passata|ieri notte|dormit|\bstat[oaie]\b|rimast|\bera(no)?\b|"
                               r"faceva|andat|\babbiamo avuto\b", re.IGNORECASE)
_RE_CALDO = re.compile(r"\bcald[oa]\b|\bfredd[oa]\b|\bgradi\b", re.IGNORECASE)
#: chi chiede: punto di domanda, interrogativo tra le prime parole, o un imperativo
_RE_CHIEDE = re.compile(
    r"\?|^\W*(?:[\w']+\W+){0,3}?(?:come?\b|com['’ ]|quant|qual[ei]?\b|quando\b|perch|che (?:temperatur|grad|cald|fredd))|"
    r"\b(?:dimmi|dammi|mostra(?:mi)?|fammi|fai|analizza(?:mi)?|riassumi(?:mi)?|confronta(?:mi)?|elenca(?:mi)?|"
    r"controlla(?:mi)?|verifica(?:mi)?|racconta(?:mi)?|calcola(?:mi)?|vorrei (?:sapere|vedere|capire)|"
    r"voglio (?:sapere|vedere|capire)|puoi|potresti|riesci|che temperatur\w*|quanti gradi)\b", re.IGNORECASE)
_RE_RACCONTA = re.compile(
    r"\b(?:ho|abbiamo|hai|ha|hanno|sono|siamo|era|erano|sembra(?:no)?|faceva|si sta(?:va)?|funziona(?:no)?)\b|"
    r"\bè\b|\be['’](?=\s)", re.IGNORECASE)


# "dove sta la caldaia?", "di che marca sono le valvole?": si chiede di una cosa, non di una serie
_RE_DI_UNA_COSA = re.compile(r"\bdov['’e]|\bchi\b|\b(?:che|quale) (?:marca|modello|tipo)\b|\bquant[ei] (?:valvole|termosifoni|caldaie)\b",
                             re.IGNORECASE)


def e_un_commento(testo: str) -> bool:
    """True se l'utente racconta qualcosa ("le valvole sono poco affidabili") invece di
    chiedere un'analisi. Parole chiave senza verbo ("temperature camere ultimi 7 giorni") sono
    una richiesta."""
    return bool(_RE_RACCONTA.search(testo or "") and not _RE_CHIEDE.search(testo or ""))


def finestra_notte(testo: str, now_ts: float, tz_name: str = ROME):
    """(da, a) della notte di cui si parla, 22:30-6:30 ora locale; None se è una notte futura.
    Durante la notte "stanotte" è quella in corso, fino a adesso."""
    tz = ZoneInfo(tz_name)
    ora = _dt.datetime.fromtimestamp(now_ts, tz)
    hm = (ora.hour, ora.minute)
    scorsa = re.search(r"scorsa|passata|ieri notte", testo, re.IGNORECASE)
    if hm >= (20, 0) and not _RE_NOTTE_PASSATA.search(testo):
        return None                                  # "stanotte" detto di sera: deve ancora venire
    fine_giorno = ora.date()
    if hm < (6, 30) and scorsa:
        fine_giorno -= _dt.timedelta(days=1)
    prima = fine_giorno - _dt.timedelta(days=1)
    da, a = periodi.fascia(contesto_a(now_ts, tz_name), prima, "22:30", fine_giorno, "06:30")
    return da / 1e6, min(a / 1e6, now_ts)


def e_domanda_di_capacita(testo: str) -> bool:
    """True per "hai accesso allo storico delle temperature?": la risposta è un fatto noto al
    sistema, non va chiesta al modello. Con un periodo esplicito è invece un'analisi."""
    low = (testo or "").lower()
    return bool(_RE_CAPACITA.search(low) and not _RE_PERIODO.search(low)
                and re.search(r"storic|registr|passat", low)
                and (_RE_TEMP.search(low) or _RE_RISC.search(low)) and len(low) < 160)


def _zone_da_testo(testo: str) -> tuple:
    low = testo.lower()
    trovate: list[str] = []
    for alias, chiavi in ALIAS.items():
        if alias in low:
            for k in chiavi:
                if k not in trovate:
                    trovate.append(k)
    return tuple(trovate)


def riconosci(testo: str, now_ts: float, tz_name: str = ROME, tema: str | None = None, prec=None) -> RichiestaSerie | None:
    """Percorso A: riconosce richieste storiche di temperatura/riscaldamento in modo
    DETERMINISTICO e ne costruisce il contratto. Ritorna None se non è una richiesta storica.
    ``tema`` e ``prec``: l'argomento già in corso e la sua ultima richiesta, da cui viene ciò che la frase non dice."""
    low = (testo or "").lower()
    e_risc = bool(_RE_RISC.search(low)) or tema == "riscaldamento"
    e_temp = bool(_RE_TEMP.search(low)) or tema == "temperatura"
    con_giorni = _RE_GIORNI.search(low) or _RE_ORE.search(low) or "settiman" in low
    notte = bool(_RE_NOTTE.search(low)) and not con_giorni
    e_temp = e_temp or (notte and bool(_RE_CALDO.search(low)))
    if not (e_risc or e_temp):
        return None
    if _RE_DI_UNA_COSA.search(low) and not (notte or _RE_PERIODO.search(low)):
        return None
    commento = not tema and e_un_commento(low)
    if commento and not (notte or _RE_PERIODO.search(low)):
        return None                                # un'opinione sulle valvole non è una richiesta
    if not (notte or _RE_STORIA.search(low) or e_risc or tema):     # per il riscaldamento accettiamo anche senza "ultimi"
        return None
    if not tema and _RE_CAPACITA.search(low) and not _RE_PERIODO.search(low):
        return None
    # periodo
    corrente_da = None
    if notte:
        f = finestra_notte(low, now_ts, tz_name)
        if f is None or f[1] - f[0] < HOUR:
            return None
        da, a = f
    else:                                          # la stessa tabella dei consumi e del diario
        c = contesto_a(now_ts, tz_name)
        letto = leggi(low, temporale.data_locale(c.adesso, c.zona))
        if letto is None and prec is not None:
            return dataclasses.replace(prec, zone=_zone_da_testo(low) or prec.zone, commento=False)
        p = entro_limite(letto or periodi.Periodo("RECENTE"))
        if isinstance(p, periodi.Irrisolto):
            return RichiestaSerie("riscaldamento" if e_risc and not commento else "temperatura", (), None, None, commento=commento, irrisolto=p)
        r = periodi.risolvi(c, p)
        if r["stato"] != "OK":
            return None                            # un periodo che deve ancora venire
        da, a = r["inizio"] / 1e6, r["fine"] / 1e6
        corrente_da = None if r["corrente_da"] is None else r["corrente_da"] / 1e6
    zone = _zone_da_testo(low) or (prec.zone if prec is not None else ())
    if not zone:
        # chi racconta la sua notte non dice in quale camera dorme: vale una zona comune
        zone = tuple(CASA["zone_racconto_notte"] if notte and commento else
                     CASA["zone_notte"] if notte else CASA["zone_predefinite"])
    metrica = "riscaldamento" if e_risc and not commento else "temperatura"
    fasce = not notte and not commento and bool(
        re.search(r"fasc|orari|mattin|pomerigg|sera|nott", low))
    return RichiestaSerie(metrica=metrica, zone=zone, da=da, a=a, fasce=fasce, commento=commento,
                          periodo="notte" if notte else "", corrente_da=corrente_da)
