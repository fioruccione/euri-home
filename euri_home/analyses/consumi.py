"""Consumi nel tempo: gas, rete, fotovoltaico, climatizzatore per giorno e per periodo.

Stesso principio di ``series_query``: il codice riconosce la domanda, fa i conti sulle variazioni
orarie dei contatori già in archivio e prepara il testo; il modello racconta soltanto. I periodi sono
giornate di calendario (ora locale). La giornata in corso resta separata dai giorni interi, perché
l'archivio si aggiorna poche volte al giorno. Il gas è una stima e viene sempre chiamato così.

Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import datetime as _dt
import itertools
import math
import re
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from euri_core.lang_it.periodi import GIORNI, MESI, leggi
from euri_core.periodi import Irrisolto, Periodo
from euri_home.casa import ASSENTI

from . import HOUR, Reader, Window, change_total, day_window, in_giorni
from .series_query import ROME, e_un_commento


@dataclass(frozen=True)
class Voce:
    chiave: str
    nome: str
    ruolo: str


VOCI = {v.chiave: v for v in (
    Voce("gas", "gas consumato (stima)", "gas_stimato"),
    Voce("rete", "elettricità prelevata dalla rete", "rete_energia"),
    Voce("fotovoltaico", "produzione del fotovoltaico", "fv_energia"),
    Voce("immessa", "elettricità immessa in rete", "rete_immessa"),
    Voce("clima", "elettricità del climatizzatore", "clima_energia_presa"),
)}
CASA_TOT = "casa"          # calcolata: rete + fotovoltaico - immessa
NOME_CASA = "consumo elettrico totale della casa"
#: con quali voci si calcola il consumo della casa, e con che segno
_SEGNI = {"rete": 1, "fotovoltaico": 1, "immessa": -1}


def assente(voce: str) -> bool:
    """L'impianto in questa casa non c'e' (dichiarato), che e' diverso da un dato che manca."""
    return {"immessa": "fotovoltaico"}.get(voce, voce) in ASSENTI


def termini() -> tuple:
    return tuple(k for k in _SEGNI if not assente(k))


INTERO = 0.95              # quota di ore sotto la quale un giorno è "parziale"
MAX_ELENCO = 14            # oltre, l'elenco è per settimane


@dataclass(frozen=True)
class RichiestaConsumi:
    voci: tuple
    da: _dt.date
    a: _dt.date                  # ultimo giorno compreso
    oggi: bool = True            # aggiungere la giornata in corso
    commento: bool = False
    irrisolto: Irrisolto | None = None   # periodo detto ma inutilizzabile: niente date e niente conti


# --------------------------------------------------------------------------- riconoscimento
_GAS = re.compile(r"\bgas\b|\bmetano\b")
_FV = re.compile(r"fotovolt|\bpannell|\bsolare\b|impianto solare")
_IMM = re.compile(r"\bimmess|\bimmission|\bimmett|(?:cedut|vendut)\w* (?:alla|in) rete")
_CLIMA = re.compile(r"climatizzator|condizionator|pompa di calore")
_ELE = re.compile(r"\bcorrente\b|elettric|\bkwh\b|\benergi|\bluce\b|dalla rete")
_GENERICO = re.compile(r"\bconsum|\bbollett")
#: la domanda riguarda una quantità, non un fatto ("ieri è venuto il tecnico del gas")
_QUANTITA = re.compile(r"\bconsum|\bspes[oaie]\b|\bspend|\bcost[aoi]|\bbollett|\bprodott|\bproduzion|\bproduc|"
                       r"\bprelev|\bimmess|\bimmett|\bkwh\b|metri cubi|\bm3\b|\bm³|\busat|\bandament|\bstoric|\bquant[oaie]\b")
_ANDAMENTO = re.compile(r"\bandament|\bstoric|\b(?:sta|stanno|va|vanno) andando|\bcom['’ ]?\s*[eè]['’]? andat|\bcome va\b|"
                        r"\btroppo\b|\btanto\b|al giorno|\bmedia\b|\bmedio\b|\bconfront|\brispetto\b|"
                        r"\baument|\bdiminu|\bcresc|\bcal(?:at|and)|"
                        r"\b(?:abbiamo|ho|avete|hai|ha|hanno) (?:\w+ )?(?:consumat|prodott|spes|usat|prelevat|immess)")
_IN_FUNZIONE = re.compile(r"^(?!.*\bcome\b).*\bsta andando\b")
_ADESSO = re.compile(r"\badesso\b|\bora\b|in questo momento|attualmente")
_PARTE_DEL_GIORNO = re.compile(r"\bstanotte\b|\bnotte\b|\bnottata\b|\bstamattina\b|\bstamani\b|\bmattin|\bpomerigg|"
                               r"\bstasera\b|\bsera\b|\bserata\b|\bfasc|ultim[ae] \d* ?or[ae]\b")
#: apparecchi senza un contatore proprio: il totale di casa non è la risposta
_APPARECCHIO = re.compile(r"\bps ?[45]\b|play ?station|\btv\b|televis|proiettor|frigo|lavatric|lavastovigl|asciugatric|"
                          r"\bforno\b|microond|computer|\bpc\b|lampad|\bluci\b|acquario|caminett|stufa|\bacqua\b|"
                          r"console|\bphon\b|ferro da stiro|\bpompa\b(?! di calore)|benzina|gasolio|\bauto\b|batteri")

_SEGUITO = re.compile(r"^\W*(?:e|ed|invece|mentre)\b")
_ALTRO_TEMA = re.compile(r"temperatur|gradi|riscald|termosif|valvol|setpoint|termostat|\bcald|\bfredd|"
                         r"\bvenut|\bdett|\bfilm\b|\bfatto\b|cucina|camer|soggiorn|bagno")


def _periodo(low: str, now_ts: float, tz_name: str):
    """(primo giorno, ultimo giorno intero, aggiungere oggi), None se non è indicato, Irrisolto se è detto ma non si può usare."""
    p = leggi(low, _dt.datetime.fromtimestamp(now_ts, ZoneInfo(tz_name)).date())
    return in_giorni(p, now_ts, tz_name) if p else None


def _seguito(low: str, voci: list, oggi, prima, now_ts, tz_name):
    """"e il gas ieri?", "e la settimana scorsa?": quello che manca (voce o periodo) viene dalla domanda
    precedente, se anche quella era sui consumi. Senza, si risponde solo se la frase è completa."""
    if not _SEGUITO.search(low) or len(low.split()) > 8 or _ALTRO_TEMA.search(low):
        return None
    p = _periodo(low, now_ts, tz_name)
    if not voci and p is None:
        return None
    if not voci or p is None:
        prec = riconosci(prima[-1], now_ts, tz_name, tuple(prima[:-1])) if prima else None
        if prec is None:
            return None
        voci = voci or list(prec.voci)
        p = p or prec.irrisolto or (prec.da, prec.a, prec.oggi)
    if isinstance(p, Irrisolto):
        return RichiestaConsumi(tuple(voci), None, None, False, irrisolto=p)
    return RichiestaConsumi(tuple(voci), p[0], min(p[1], oggi - _dt.timedelta(days=1)), p[2])


def _voci(low: str) -> list:
    voci: list[str] = []
    for rx, chiavi in ((_GAS, ("gas",)), (_FV, ("fotovoltaico",)), (_IMM, ("immessa",)),
                       (_CLIMA, ("clima",)), (_ELE, ("rete", "fotovoltaico", "immessa"))):
        if rx.search(low):
            voci += [c for c in chiavi if c not in voci]
    return voci


def voci_nominate(low: str) -> list:
    """Le voci di cui parla un messaggio, che chieda dei numeri oppure no."""
    voci = _voci(low)
    if _APPARECCHIO.search(low) and not (_GAS.search(low) or _FV.search(low) or _CLIMA.search(low)):
        return []
    if _FV.search(low) and not _IMM.search(low):       # "piu' pannelli, cosi' ho corrente la sera": si parla dei pannelli
        voci = [v for v in voci if v not in ("rete", "immessa")]
    return voci or (["gas", "rete", "fotovoltaico", "immessa"] if _GENERICO.search(low) else [])


def riconosci(testo: str, now_ts: float, tz_name: str = ROME, prima: tuple = ()) -> RichiestaConsumi | None:
    """``prima``: i messaggi precedenti della persona, dal più vecchio. Domanda sui consumi nel tempo -> richiesta. None se si chiede altro: il valore di adesso, un
    apparecchio senza contatore, una parte della giornata, oppure se si parla d'altro."""
    low = (testo or "").lower()
    voci = _voci(low)
    if _APPARECCHIO.search(low) and not (_GAS.search(low) or _FV.search(low) or _CLIMA.search(low)):
        return None
    if _PARTE_DEL_GIORNO.search(low):
        return None
    oggi = _dt.datetime.fromtimestamp(now_ts, ZoneInfo(tz_name)).date()
    if not _ADESSO.search(low):
        s = _seguito(low, voci, oggi, prima, now_ts, tz_name)
        if s is not None:
            return s
    if not voci and _GENERICO.search(low):
        voci = ["gas", "rete", "fotovoltaico", "immessa"]
    if not voci or not (_QUANTITA.search(low) or _ANDAMENTO.search(low)):
        return None
    p = _periodo(low, now_ts, tz_name)
    if p is None:
        if _ADESSO.search(low) or not _ANDAMENTO.search(low):
            return None                       # "quanto consumiamo adesso?": risponde lo stato di casa
        if voci == ["clima"] and _IN_FUNZIONE.search(low) and not _QUANTITA.search(low):
            return None                       # "il climatizzatore sta andando?": e' acceso, non i consumi
        p = in_giorni(Periodo("RECENTE"), now_ts, tz_name)
        esplicito = False
    else:
        esplicito = True
    commento = e_un_commento(low)
    if commento and not (esplicito and re.search(r"consum|spes[oaie]\b|bollett|prodott|kwh", low)):
        return None
    if isinstance(p, Irrisolto):
        return RichiestaConsumi(tuple(voci), None, None, False, commento, p)
    if p[0] > oggi or (p[1] < p[0] and not p[2]):
        return None
    return RichiestaConsumi(tuple(voci), p[0], min(p[1], oggi - _dt.timedelta(days=1)), p[2], commento)


def di_passaggio(testo: str) -> bool:
    """True se i consumi sono solo nominati in un'analisi del riscaldamento o delle temperature
    ("analizza le temperature e gli orari, per ridurre i consumi"): nessun contatore è indicato."""
    low = (testo or "").lower()
    return not any(rx.search(low) for rx in (_GAS, _FV, _IMM, _CLIMA, _ELE)) \
        and bool(re.search(r"temperatur|setpoint|termostat|valvol", low))


# --------------------------------------------------------------------------- calcolo
def _giorni(da: _dt.date, a: _dt.date) -> list:
    return [da + _dt.timedelta(days=i) for i in range((a - da).days + 1)]


def _giorno(rd: Reader, ent, d: _dt.date, tz: str) -> dict:
    w = day_window(d, tz)
    q = change_total(rd, ent, w, ent.id)
    cop = len(rd.hourly(ent, w)) / w.hours
    esclusi = any(f.startswith("salto_escluso") for f in q.flags)
    return {"giorno": d.isoformat(), "valore": q.value, "copertura": min(cop, 1.0),
            "intero": q.value is not None and cop >= INTERO and not esclusi}


def _riassunto(giorni: list) -> dict:
    interi = [g for g in giorni if g["intero"]]
    noti = [g for g in giorni if g["valore"] is not None]
    out = {"giorni": giorni, "n_interi": len(interi), "n_chiesti": len(giorni),
           "totale": math.fsum(g["valore"] for g in noti) if noti else None,
           "completo": len(interi) == len(giorni) and bool(giorni),
           "media": math.fsum(g["valore"] for g in interi) / len(interi) if interi else None}
    if len(interi) > 1:
        out["massimo"] = max(interi, key=lambda g: g["valore"])
        out["minimo"] = min(interi, key=lambda g: g["valore"])
    return out


def _somma_casa(per_voce: dict) -> list | None:
    """Consumo della casa giorno per giorno, solo dove tutte le misure che servono sono intere."""
    tt = termini()
    if not all(k in per_voce for k in tt):
        return None
    out = []
    for gg in zip(*(per_voce[k] for k in tt)):
        ok = all(g["intero"] for g in gg)
        out.append({"giorno": gg[0]["giorno"], "intero": ok, "copertura": min(g["copertura"] for g in gg),
                    "valore": sum(_SEGNI[k] * g["valore"] for k, g in zip(tt, gg)) if ok else None})
    return out


def _parziale_oggi(rd: Reader, ent, oggi: _dt.date, now_ts: float, tz: str) -> dict | None:
    """Oggi fino all'ultima ora acquisita, e la media delle stesse ore nei 7 giorni prima."""
    intera = day_window(oggi, tz)
    righe = rd.hourly(ent, Window(oggi, intera.start, now_ts, intera.tz))
    if not righe:
        return None
    fine = min(righe[-1][0] + HOUR, now_ts)
    ore = round((fine - intera.start) / HOUR)
    q = change_total(rd, ent, Window(oggi, intera.start, fine, intera.tz), ent.id)
    if q.value is None or ore < 1:
        return None
    simili = []
    for k in range(1, 8):
        w = day_window(oggi - _dt.timedelta(days=k), tz)
        ora_fine = _dt.datetime.fromtimestamp(fine, w.tz)
        f = _dt.datetime(w.day.year, w.day.month, w.day.day, ora_fine.hour, tzinfo=w.tz).timestamp()
        if f <= w.start:
            continue
        p = Window(w.day, w.start, f, w.tz)
        if len(rd.hourly(ent, p)) >= INTERO * p.hours:
            v = change_total(rd, ent, p, ent.id).value
            if v is not None:
                simili.append(v)
    return {"valore": q.value, "fino_alle": intera.local(fine), "intero": len(righe) >= INTERO * ore,
            "media_stesse_ore": math.fsum(simili) / len(simili) if len(simili) >= 3 else None,
            "giorni_confronto": len(simili)}


def esegui(series, catalog, scope, r: RichiestaConsumi, now_ts: float, tz_name: str = ROME) -> dict:
    rd = Reader(series, catalog, scope)
    oggi = _dt.datetime.fromtimestamp(now_ts, ZoneInfo(tz_name)).date()
    giorni = _giorni(r.da, r.a) if r.a >= r.da else []
    n = len(giorni)
    prima = _giorni(r.da - _dt.timedelta(days=n), r.da - _dt.timedelta(days=1)) if n else []
    out = {"metrica": "consumi", "voci": list(r.voci), "commento": r.commento, "da": r.da.isoformat(),
           "a": r.a.isoformat() if n else None, "n_giorni": n, "oggi": oggi.isoformat() if r.oggi else None,
           "generato_da": "codice deterministico (nessun calcolo del modello)", "risultati": []}
    ora, allora, og = {}, {}, {}
    for k in r.voci:
        if assente(k):
            out.setdefault("assenti", []).append(VOCI[k].nome)
            continue
        ent = catalog.by_role(VOCI[k].ruolo)
        if ent is None:
            out["risultati"].append({"voce": k, "nome": VOCI[k].nome, "disponibile": False})
            continue
        ora[k] = [_giorno(rd, ent, d, tz_name) for d in giorni]
        allora[k] = [_giorno(rd, ent, d, tz_name) for d in prima]
        og[k] = _parziale_oggi(rd, ent, oggi, now_ts, tz_name) if r.oggi else None
        out["risultati"].append(_voce(k, VOCI[k].nome, ent.canonical_unit, ent.kind, ora[k], allora[k], og[k]))
    casa = _somma_casa(ora)
    if casa is not None:
        p = [og[k] for k in termini()]
        parz = None
        if all(p) and len({x["fino_alle"] for x in p}) == 1:
            s = lambda c: None if any(x[c] is None for x in p) else sum(_SEGNI[k] * x[c] for k, x in zip(termini(), p))
            parz = {"valore": s("valore"), "fino_alle": p[0]["fino_alle"], "intero": all(x["intero"] for x in p),
                    "media_stesse_ore": s("media_stesse_ore"), "giorni_confronto": min(x["giorni_confronto"] for x in p)}
        out["risultati"].insert([x["voce"] for x in out["risultati"]].index("rete"),
                                _voce(CASA_TOT, NOME_CASA, "kWh", "calculated", casa, _somma_casa(allora), parz))
    prezzo = catalog.settings.get("gas_price_eur_m3")
    out["prezzo_gas"] = float(prezzo) if prezzo else None
    return out


def _voce(k, nome, unita, tipo, giorni, prima, oggi) -> dict:
    v = {"voce": k, "nome": nome, "unita": unita, "tipo": tipo, "disponibile": True, "oggi": oggi,
         **_riassunto(giorni)}
    p = _riassunto(prima) if prima else None
    if p and p["completo"] and v["completo"] and p["totale"]:
        v["prima"] = {"da": prima[0]["giorno"], "a": prima[-1]["giorno"], "totale": p["totale"],
                      "differenza": v["totale"] - p["totale"],
                      "percento": (v["totale"] - p["totale"]) / p["totale"] * 100}
    return v


# --------------------------------------------------------------------------- testo per il modello
def num(v, dec=1) -> str:
    return "n.d." if v is None else ("%.*f" % (dec, v)).replace(".", ",").replace("-0,0", "0,0")


def _nome_giorno(iso: str) -> str:
    d = _dt.date.fromisoformat(iso)
    return "%s %d %s" % (GIORNI[d.weekday()], d.day, MESI[d.month - 1])


_NATURA = {"measured": "misura", "estimated": "STIMA, non una misura", "calculated": "calcolo"}


def _righe_voce(v: dict, prezzo) -> list:
    nome, u = v["nome"], v["unita"]
    righe = ["\n[%s] in %s, %s" % (nome.upper(), u, _NATURA.get(v["tipo"], "calcolo"))]
    if v["giorni"]:
        if v["totale"] is None:
            righe.append("- %s: nessun dato in archivio per questo periodo." % nome)
        elif v["n_chiesti"] == 1:
            g = v["giorni"][0]
            righe.append("- %s, %s: %s%s %s." % (nome, _nome_giorno(g["giorno"]), "" if g["intero"] else "almeno ",
                                                num(g["valore"]), u))
        else:
            righe.append("- %s, totale: %s%s %s su %d giorni%s; media %s %s al giorno." % (
                nome, "" if v["completo"] else "almeno ", num(v["totale"]), u, v["n_chiesti"],
                "" if v["completo"] else " (solo %d con dati interi)" % v["n_interi"], num(v["media"]), u))
            noti = [g["giorno"] for g in v["giorni"] if g["valore"] is not None]
            if noti[0] != v["giorni"][0]["giorno"]:
                righe.append("- %s: i dati in archivio cominciano da %s, prima non c'è nulla: dillo." % (
                    nome, _nome_giorno(noti[0])))
            if v["n_chiesti"] <= MAX_ELENCO:
                righe.append("- %s, giorno per giorno: %s." % (nome, "; ".join(
                    "%s %s" % (_nome_giorno(g["giorno"]), "nessun dato" if g["valore"] is None else
                               ("" if g["intero"] else "almeno ") + num(g["valore"])) for g in v["giorni"])))
            else:
                righe.append("- %s, per settimana: %s." % (nome, "; ".join(
                    itertools.dropwhile(lambda s: s.endswith("nessun dato"), _settimane(v["giorni"])))))     # quelle prima dell'archivio sono gia' dette
            if v.get("massimo"):
                righe.append("- %s, giorno più alto: %s con %s %s; giorno più basso: %s con %s %s." % (
                    nome, _nome_giorno(v["massimo"]["giorno"]), num(v["massimo"]["valore"]), u,
                    _nome_giorno(v["minimo"]["giorno"]), num(v["minimo"]["valore"]), u))
        p = v.get("prima")
        if p:
            quando = _nome_giorno(p["da"]) if p["da"] == p["a"] else "da %s a %s" % (_nome_giorno(p["da"]), _nome_giorno(p["a"]))
            verso = "in più" if p["differenza"] > 0 else "in meno"
            righe.append("- %s, periodo precedente uguale (%s): %s %s; adesso %s %s %s (%s%%)." % (
                nome, quando, num(p["totale"]), u, num(abs(p["differenza"])), u, verso, num(abs(p["percento"]), 0)))
        elif v["totale"] is not None:
            righe.append("- %s, periodo precedente: dati non completi, nessun confronto possibile." % nome)
        if v["voce"] == "gas" and prezzo and v["totale"] is not None:
            righe.append("- costo del gas nel periodo (stima, solo materia al prezzo di %s euro al m³): %s euro." % (
                num(prezzo, 3), num(v["totale"] * prezzo)))
    o = v["oggi"]
    if o:
        r = "- %s, OGGI fino alle %s (giornata non finita): %s%s %s" % (
            nome, o["fino_alle"], "" if o["intero"] else "almeno ", num(o["valore"]), u)
        if o["media_stesse_ore"] is not None:
            r += "; nelle stesse ore, media dei %d giorni prima: %s %s" % (o["giorni_confronto"], num(o["media_stesse_ore"]), u)
        righe.append(r + ".")
    return righe


def _settimane(giorni: list) -> list:
    out, blocco = [], []
    for g in giorni + [None]:
        if g is None or (blocco and _dt.date.fromisoformat(g["giorno"]).weekday() == 0):
            noti = [x["valore"] for x in blocco if x["valore"] is not None]
            interi = all(x["intero"] for x in blocco)
            out.append("%s-%s %s" % (_breve(blocco[0]["giorno"]), _breve(blocco[-1]["giorno"]),
                                     ("" if interi else "almeno ") + num(math.fsum(noti)) if noti else "nessun dato"))
            blocco = []
        if g is not None:
            blocco.append(g)
    return out


def _breve(iso: str) -> str:
    d = _dt.date.fromisoformat(iso)
    return "%d %s" % (d.day, MESI[d.month - 1])


def rendi(dati: dict) -> str | None:
    ris = [v for v in dati.get("risultati", []) if v.get("disponibile")]
    if not ris:
        return None if not dati.get("assenti") or dati.get("risultati") else (
            "DATI STORICI DEI CONSUMI: in questa casa l'impianto non c'è, quindi non esiste un dato per: %s." % ", ".join(dati["assenti"]))
    righe = ["DATI STORICI DEI CONSUMI richiesti in questo messaggio, calcolati adesso dal codice sui contatori "
             "registrati in archivio."]
    if dati["n_giorni"] == 1:
        righe.append("Periodo: %s, giornata intera." % _nome_giorno(dati["da"]))
    elif dati["n_giorni"]:
        ultimi = dati["oggi"] and _dt.date.fromisoformat(dati["da"]).weekday() != 0
        righe.append("Periodo: %sda %s a %s, %d giorni interi%s." % (
            "ultimi %d giorni, " % dati["n_giorni"] if ultimi else "", _nome_giorno(dati["da"]), _nome_giorno(dati["a"]), dati["n_giorni"],
            "; oggi è a parte" if dati["oggi"] else ""))
    else:
        righe.append("Periodo: solo oggi, giornata non finita.")
    for v in ris:
        righe += _righe_voce(v, dati.get("prezzo_gas"))
    voci = {v["voce"] for v in ris}
    if dati["oggi"] and not any(v["oggi"] for v in ris):
        righe.append("\nDi oggi non c'è ancora nessuna lettura in archivio: dillo.")
    righe.append("\nLimiti di questi dati:")
    if "gas" in voci:
        righe.append("- il gas è una stima: manca la lettura del contatore, quindi chiamalo sempre stima;")
    if CASA_TOT in voci:
        righe.append("- in questa casa non ci sono pannelli: il consumo totale è quello prelevato dalla rete;" if assente("fotovoltaico")
                     else "- consumo totale della casa = prelievo dalla rete + fotovoltaico - energia immessa; il prelievo è "
                     "solo la parte presa dalla rete;")
    if voci - {"gas"}:
        righe.append("- il costo dell'elettricità non è registrato;")
    righe.append("- i dati dicono quanto, non perché: le cause non sono registrate.")
    return "\n".join(righe)


# --------------------------------------------------------------------------- verifica di una risposta
_VAL = re.compile(r"(?<![\w.,/:])(\d+(?:[.,]\d+)?)\s*(m³|m3|metri cubi|kwh|chilowattora|%|€|euro)", re.I)
_NOMI = {"gas": r"\bgas\b", "fotovoltaico": r"fotovolt|pannell|solar|prodo|produzion", "immessa": r"immess|cedut|immett",
         "clima": r"climatizzator|condizionator", "rete": r"prelev|preliev|dalla rete|\bpres[aoi]\b",
         "casa": r"consumo (?:elettrico )?(?:totale|complessiv)|(?:totale|complessiv\w*) della casa|la casa ha|consumo elettrico"}


def valori_attesi(dati: dict) -> dict:
    """{voce: {giorno ISO | 'periodo': valori ammessi}}, arrotondati come nel testo o all'intero."""
    out = {}
    for v in dati.get("risultati", []):
        if not v.get("disponibile"):
            continue
        d = out.setdefault(v["voce"], {"periodo": set()})

        def metti(dove, *xs):
            for x in xs:
                if x is not None:
                    d.setdefault(dove, set()).update({round(abs(x), 1), float(round(abs(x)))})
        metti("periodo", v["totale"], v["media"])
        for g in v["giorni"]:
            metti(g["giorno"], g["valore"])
        for s in _settimane(v["giorni"]) if v["n_chiesti"] > MAX_ELENCO else ():
            m = re.search(r"(\d+,\d)$", s)
            metti("periodo", float(m.group(1).replace(",", ".")) if m else None)
        if v.get("prima"):
            metti("periodo", v["prima"]["totale"], v["prima"]["differenza"], v["prima"]["percento"])
        if v["oggi"]:
            metti("periodo", v["oggi"]["valore"], v["oggi"]["media_stesse_ore"])
        if v["voce"] == "gas" and dati.get("prezzo_gas") and v["totale"] is not None:
            metti("periodo", v["totale"] * dati["prezzo_gas"])
            d["periodo"].add(round(dati["prezzo_gas"], 3))
    return out


def verifica(risposta: str, dati: dict) -> list:
    """[(valore, unità, voce, esito, riga)]: ``corretto`` | ``voce_errata`` | ``giorno_errato`` | ``sconosciuto``."""
    attesi, out, titolo = valori_attesi(dati), [], None
    date = {g: re.compile(r"\b%d(?:°)?\s+%s\b" % (_dt.date.fromisoformat(g).day, MESI[_dt.date.fromisoformat(g).month - 1]), re.I)
            for q in attesi.values() for g in q if g != "periodo"}
    for riga in risposta.replace("*", "").splitlines():
        trovate = [k for k, rx in _NOMI.items() if re.search(rx, riga, re.I)]
        if len(trovate) == 1:
            titolo = trovate[0]
        for m in _VAL.finditer(riga):
            v, u = float(m.group(1).replace(",", ".")), m.group(2).lower()
            gas = u in ("m³", "m3", "metri cubi", "euro", "€")
            dove = {k for k, q in attesi.items() if (k == "gas") == gas or u == "%"
                    for vs in q.values() if v in vs}
            vicina, pos = None, -1
            for k, rx in _NOMI.items():
                if k == "gas":
                    continue                     # i kWh non sono mai del gas
                for x in re.finditer(rx, riga[:m.start()], re.I):
                    if x.end() > pos:
                        vicina, pos = k, x.end()
            voce = "gas" if gas else vicina or (titolo if titolo != "gas" else None)
            if not dove:
                esito = "sconosciuto"
            elif voce and voce in attesi and voce not in dove:
                esito = "voce_errata"
            else:
                esito = "corretto"
                citati = [g for g, rx in date.items() if rx.search(riga)]
                k = voce if voce in dove else sorted(dove)[0]
                if len(citati) == 1 and v not in attesi[k].get(citati[0], ()) and v not in attesi[k]["periodo"]:
                    esito = "giorno_errato"
            out.append((v, u, voce, esito, riga.strip()[:160]))
    return out
