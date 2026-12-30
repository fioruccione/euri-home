"""Diario di casa: i fatti notevoli dei giorni passati, con data e numeri.

Non è una tabella: si ricalcola ogni volta dall'archivio, che conserva per sempre le variazioni orarie e il
registro degli eventi. Così copre anche il passato e una correzione dei dati si vede subito. Il codice decide che
cosa è notevole con soglie scritte qui; il modello racconta soltanto. Gli eventi si dichiarano in casa.json
(``diario.eventi``) solo dopo aver verificato che il registro dica il vero: molte automazioni partono a vuoto.

Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import datetime as _dt
import re
import statistics
from dataclasses import dataclass, replace
from zoneinfo import ZoneInfo

from euri_core.lang_it.periodi import GIORNI, MESI, NUMERI, leggi
from euri_core.periodi import Irrisolto, Periodo

from .. import casa
from . import HOUR, Reader, day_window, in_giorni
from . import consumi as cs
from . import intenti as it
from .series_query import ROME

G = _dt.timedelta
EVENTI = tuple((casa.CASA.get("diario") or {}).get("eventi", ()))
MAX_FATTI = 12
MAX_GIORNI_EVENTO = 14
#: voce -> (scarto minimo che conta, si segnala anche il basso)
SCARTO = {"gas": (2.0, True), cs.CASA_TOT: (6.0, True), "fotovoltaico": (2.0, False), "clima": (3.0, False)}
NOMI = {"gas": "gas (stima)", cs.CASA_TOT: "consumo elettrico della casa", "fotovoltaico": "produzione dei pannelli",
        "clima": "elettricità del climatizzatore"}
TEMP = "t_esterna"
INIZIO = _dt.date(2020, 1, 1)


@dataclass(frozen=True)
class RichiestaDiario:
    tema: str                    # "tutto" | "eventi" | "freddo" | "caldo" | "blackout" | "perche"
    da: _dt.date
    a: _dt.date                  # ultimo giorno intero compreso
    oggi: bool = True
    eventi: tuple = ()
    commento: bool = False
    conta: bool = False          # "quante volte": basta il totale, l'elenco degli orari confonde il modello
    regola: str = ""             # che cosa ha deciso: va nel registro dei percorsi
    generica: bool = False       # nessun periodo detto: vale anche lo stato di adesso
    seguito: bool = False        # "e quando?": la domanda da sola non dice di che cosa si parla
    irrisolto: Irrisolto | None = None   # periodo detto ma inutilizzabile: niente date e niente conti


# --------------------------------------------------------------------------- riconoscimento
_ESTREMO = re.compile(r"\b(?:giorn\w+|giornata|notte|quando)\b.*\bpi[uùú]['’]? (fredd|cald)|\bpi[uùú]['’]? (fredd|cald)\w*\b.*\b(?:giorn|mese|anno)")
_CHIEDE = re.compile(r"\?|^\W*(?:e |euri,? |ma )?(?:quand|quant|a che ora|qual|che |ha |hanno |è |e' |c'è |ci sono |l'ultima)")
_BLACKOUT = re.compile(r"\bblack ?-?out\b|\b(?:andata via|mancata|saltata) (?:la |a )?(?:corrente|luce)\b|interruzion\w+ di corrente")
_PERCHE = re.compile(r"\bperch[eéè]\b|\bcome mai\b|\ba (?:che )?cosa (?:è|e'|era) dovut")
_CONSUMO = re.compile(r"\bgas\b|\bconsum|\bcorrente\b|\belettric|\bclimatizzator|\briscaldament|\bcaldaia\b")
_ADESSO = re.compile(r"\badesso\b|\bora\b(?! di)|in questo momento")
_TEMI = frozenset(it.VOCABOLARIO) - {"CHIEDE", "RACCONTA", "CASA"}     # concetti che danno un argomento proprio
_NOTE = frozenset(MESI) | frozenset(GIORNI) | frozenset(NUMERI) | {"lunedi", "martedi", "mercoledi", "giovedi", "venerdi"}
_SEMPRE = re.compile(r"\bfinora\b|\bda sempre\b|da quando|(?<!come )\bmai\b")
_QUANDO = frozenset("quando ora ore orari esattamente preciso dimmelo volta volte".split())


def _periodo(low, now_ts, tz_name):
    oggi = _dt.datetime.fromtimestamp(now_ts, ZoneInfo(tz_name)).date()
    p = leggi(low, oggi, mese_nudo=True)           # un mese nominato non si perde mai in silenzio ("raccontami dicembre")
    if not isinstance(p, Irrisolto) and (p is None or p.chiave in ("OGGI", "IERI", "RECENTE")) and _SEMPRE.search(low):
        p = Periodo("DA_DATA", 1, INIZIO.isoformat())
    return in_giorni(p, now_ts, tz_name) if p else None


def _recente(now_ts, tz_name):
    return in_giorni(Periodo("RECENTE"), now_ts, tz_name)


def riconosci(testo, now_ts, tz_name=ROME, prima=(), anche_tecnico=False):
    low = " ".join((testo or "").lower().replace("’", "'").split())
    if not low or cs._PARTE_DEL_GIORNO.search(low) and not _ESTREMO.search(low):
        return None
    oggi = _dt.datetime.fromtimestamp(now_ts, ZoneInfo(tz_name)).date()
    p = _periodo(low, now_ts, tz_name)
    ieri = oggi - G(days=1)
    detto = p is not None and not isinstance(p, Irrisolto)         # un periodo con le sue date
    if detto and p[1] < INIZIO or re.search(r"\b1\d{3}\b", low):      # "il 14 luglio 1789": storia, non casa
        return None
    if _ADESSO.search(low) and p is None:
        return None
    letto = it.leggi(testo, _NOTE)

    def fai(tema, base, ev=(), regola=None):
        q = p or base
        if isinstance(q, Irrisolto):
            return RichiestaDiario(tema, None, None, False, tuple(ev), regola=regola or tema, irrisolto=q)
        if q[0] > oggi:
            return None
        return RichiestaDiario(tema, q[0], min(q[1], ieri), q[2], tuple(ev), conta=bool(re.search(r"\bquant", low)),
                               regola=regola or tema, generica=p is None and regola in ("attenzione", "problemi"))
    # "sì, dimmi quando" dopo "quante volte...?": stessi eventi e periodo, con gli orari
    if prima and re.search(r"\bquando\b|\ba che ora\b|\bin che giorn", low) and set(letto.ignote) <= _QUANDO and not letto.concetti & _TEMI:
        prec = riconosci(prima[-1], now_ts, tz_name, tuple(prima[:-1]))
        if prec and prec.tema == "eventi":
            return replace(prec, conta=False, seguito=True, regola="seguito: quando")
    # "e a novembre?", "e ieri?": stesso tema della domanda precedente
    if p and prima and cs._SEGUITO.search(low) and not letto.ignote and not letto.concetti & _TEMI:
        prec = riconosci(prima[-1], now_ts, tz_name, tuple(prima[:-1]))
        return fai(prec.tema, p, prec.eventi, "seguito: " + prec.regola.replace("seguito: ", "")) if prec else None
    if _BLACKOUT.search(low) and _CHIEDE.search(low):
        return fai("blackout", (INIZIO, ieri, True))
    if _PERCHE.search(low) and _CONSUMO.search(low) and p and (not detto or p[0] == p[1] and p[1] < oggi):
        return fai("perche", p)
    m = _ESTREMO.search(low)
    if m and not re.search(r"camer|soggiorn|cucina|garage|corridoio|stanz", low):
        return fai("freddo" if "fredd" in m.group(0) else "caldo", (INIZIO, ieri, False))
    regola = it.scegli(letto, p is not None, anche_tecnico)
    if regola:
        return fai("tutto", (INIZIO, ieri, True) if "memori" in low else _recente(now_ts, tz_name), regola=regola)
    ev = [e["chiave"] for e in EVENTI if re.search(r"\b(?:%s)" % "|".join(e["parole"]), low)]
    if ev and _CHIEDE.search(low) and (p or re.search(r"\bquand|\bquante|\bultim|\bmai\b", low)):
        return fai("eventi", (INIZIO, ieri, True), ev)
    return None


def ha_periodo(testo, now_ts, tz_name=ROME):
    """Il messaggio nomina un periodo passato ("ieri", "a dicembre")?"""
    p = _periodo(" ".join((testo or "").lower().replace("’", "'").split()), now_ts, tz_name)
    return isinstance(p, Irrisolto) or p is not None and p[0] <= _dt.datetime.fromtimestamp(now_ts, ZoneInfo(tz_name)).date()


def dubbio(testo, now_ts, tz_name=ROME):
    """La richiesta che varrebbe se il messaggio chiedesse davvero i fatti di casa; None se non c'è dubbio da sciogliere."""
    low = " ".join((testo or "").lower().replace("’", "'").split())
    oggi = _dt.datetime.fromtimestamp(now_ts, ZoneInfo(tz_name)).date()
    p = _periodo(low, now_ts, tz_name)
    if not low or cs._PARTE_DEL_GIORNO.search(low) or re.search(r"\b1\d{3}\b", low) or (_ADESSO.search(low) and p is None):
        return None
    fermo = isinstance(p, Irrisolto)
    if p is not None and not fermo and (p[0] > oggi or p[1] < INIZIO) or not it.dubbia(it.leggi(testo, _NOTE), p is not None):
        return None
    if fermo:
        return RichiestaDiario("tutto", None, None, False, regola="semantica", irrisolto=p)
    q = p or _recente(now_ts, tz_name)
    return RichiestaDiario("tutto", q[0], min(q[1], oggi - G(days=1)), q[2], regola="semantica", generica=p is None)


# --------------------------------------------------------------------------- calcolo
def _serie_giorni(rd, catalog, voce, da, a, tz):
    giorni = cs._giorni(da, a)
    if voce == cs.CASA_TOT:
        per = {}
        for k in ("rete", "fotovoltaico", "immessa"):
            e = catalog.by_role(cs.VOCI[k].ruolo)
            if e is None:
                return []
            per[k] = [cs._giorno(rd, e, d, tz) for d in giorni]
        return cs._somma_casa(per)
    e = catalog.by_role(cs.VOCI[voce].ruolo)
    return [] if e is None else [cs._giorno(rd, e, d, tz) for d in giorni]


def _temperature(rd, catalog, da, a, tz):
    e = catalog.by_role(TEMP)
    out = []
    for d in cs._giorni(da, a) if e else ():
        w = day_window(d, tz)
        r = [x for x in rd.hourly(e, w) if x[2] is not None and x[3] is not None]
        if len(r) >= 0.75 * w.hours:
            lo, hi = min(r, key=lambda x: x[2]), max(r, key=lambda x: x[3])
            out.append({"giorno": d.isoformat(), "min": lo[2], "max": hi[3]})
    return out


def _primo(series, scope, ent_id):
    r = series._conn.execute("SELECT min(start_ts) FROM samples_hourly WHERE entity_id = ? AND scope = ?", (ent_id, scope.value)).fetchone()
    return r[0] if r else None


def fatti_voce(voce, serie, da, a):
    """Giorni fuori dal solito, raddoppi e massimi: ogni giorno è giudicato solo con ciò che c'era prima."""
    minimo, anche_basso = SCARTO[voce]
    n, u = NOMI[voce], "m³" if voce == "gas" else "kWh"
    interi = [g for g in serie if g["intero"]]
    out, record = [], None
    for i, g in enumerate(interi):
        d, v = _dt.date.fromisoformat(g["giorno"]), g["valore"]
        if not da <= d <= a:
            continue
        prec, frasi, forza = interi[max(0, i - 14):i], [], 0.0
        if len(prec) >= 7:
            med = statistics.median(x["valore"] for x in prec)
            mad = 1.4826 * statistics.median(abs(x["valore"] - med) for x in prec)
            soglia = max(2.5 * mad, 0.35 * med, minimo)
            if abs(v - med) >= soglia and (v > med or anche_basso):
                frasi.append("%s del solito (nei %d giorni prima il valore tipico era %s)" % (
                    "molto più alto" if v > med else "molto più basso", len(prec), cs.num(med)))
                forza = abs(v - med) / soglia
        ieri = interi[i - 1] if i and _dt.date.fromisoformat(interi[i - 1]["giorno"]) == d - G(days=1) else None
        if ieri and voce != "fotovoltaico" and not frasi and v >= 2 * ieri["valore"] and v - ieri["valore"] >= 2 * minimo:
            frasi.append("più del doppio del giorno prima (%s)" % cs.num(ieri["valore"]))
            forza = 1.0
        f = {"giorno": g["giorno"], "voce": voce, "valore": v, "forza": forza}
        if i >= 14 and v > max(x["valore"] for x in interi[:i]):
            record = dict(f, forza=max(forza, 1.5), testo="%s %s %s, il valore più alto da quando ci sono i dati (%s)%s" % (
                n, cs.num(v), u, cs._breve(interi[0]["giorno"]), "; " + frasi[0] if frasi else ""))
        if frasi:
            out.append(dict(f, testo="%s %s %s, %s" % (n, cs.num(v), u, frasi[0])))
    if record:                                    # di più massimi di seguito resta solo l'ultimo, il più alto
        out = [x for x in out if x["giorno"] != record["giorno"]] + [record]
    return out


def _dal(iso):
    d = _dt.date.fromisoformat(iso)
    return ("dall'" if d.day in (8, 11) else "dal ") + cs._breve(iso)


def _eventi(rd, scelti, da, a_ts, tz, fino):
    z = ZoneInfo(tz)
    inizio = _dt.datetime(da.year, da.month, da.day, tzinfo=z).timestamp()
    out = {}
    for c in rd.series.changes(0.0, fino, scope=rd.scope):
        for e in scelti:
            if c.entity_id == e["entita"] and e.get("contiene", "") in c.what:
                r = out.setdefault(e["chiave"], {"dal": None, "giorni": {}, "n": 0})
                t = _dt.datetime.fromtimestamp(c.ts, z)
                r["dal"] = r["dal"] or t.date().isoformat()
                if inizio <= c.ts < a_ts:
                    r["n"] += 1; r["giorni"].setdefault(t.date().isoformat(), []).append(t.strftime("%H:%M"))
    return out


def esegui(series, catalog, scope, r, now_ts, tz_name=ROME):
    rd = Reader(series, catalog, scope)
    z = ZoneInfo(tz_name)
    oggi = _dt.datetime.fromtimestamp(now_ts, z).date()
    fine = r.a if r.a >= r.da else None
    out = {"metrica": "diario", "tema": r.tema, "conta": r.conta, "seguito": r.seguito, "regola": r.regola, "confronto": [], "commento": False, "da": r.da.isoformat(), "a": fine and fine.isoformat(),
           "oggi": None, "voci": [], "fatti": [], "estremi": [], "eventi": [],
           "generato_da": "codice deterministico (nessun calcolo del modello)"}
    primi = []
    if r.tema == "tutto" and fine:
        for v in SCARTO:
            e = catalog.by_role(cs.VOCI["rete" if v == cs.CASA_TOT else v].ruolo)
            t0 = _primo(series, scope, e.id) if e else None
            if t0 is None:
                continue
            serie = _serie_giorni(rd, catalog, v, _dt.datetime.fromtimestamp(t0, z).date(), fine, tz_name)
            interi = [g for g in serie or [] if g["intero"]]
            if not interi or interi[-1]["giorno"] < r.da.isoformat():
                continue
            primi.append(interi[0]["giorno"])
            out["voci"].append({"voce": v, "dal": interi[0]["giorno"]})
            out["fatti"] += fatti_voce(v, serie, r.da, fine)
            mio = [g for g in interi if g["giorno"] >= r.da.isoformat()]
            if len(mio) >= 5 and v != "clima":
                x = max(mio, key=lambda g: g["valore"])
                out["estremi"].append({"giorno": x["giorno"], "testo": "%s, giorno più alto: %s con %s %s" % (
                    NOMI[v], cs._nome_giorno(x["giorno"]), cs.num(x["valore"]), "m³" if v == "gas" else "kWh")})
    if r.tema == "perche" and fine:
        prima = r.da - G(days=1)
        for v in ("gas", cs.CASA_TOT, "clima"):
            x = {g["giorno"]: g["valore"] for g in _serie_giorni(rd, catalog, v, prima, r.da, tz_name) or [] if g["intero"]}
            if r.da.isoformat() in x:
                u = "m³" if v == "gas" else "kWh"
                out["confronto"].append("%s: %s %s%s" % (NOMI[v], cs.num(x[r.da.isoformat()]), u, " (il giorno prima %s %s)" % (
                    cs.num(x[prima.isoformat()]), u) if prima.isoformat() in x else ""))
        for t in _temperature(rd, catalog, prima, r.da, tz_name):
            out["confronto"].append("temperatura esterna%s: minima %s °C, massima %s °C" % (
                "" if t["giorno"] == r.da.isoformat() else " del giorno prima", cs.num(t["min"]), cs.num(t["max"])))
    if r.tema in ("tutto", "freddo", "caldo") and fine:
        e = catalog.by_role(TEMP)
        t0 = _primo(series, scope, e.id) if e else None
        if t0 is not None:
            tt = _temperature(rd, catalog, max(r.da, _dt.datetime.fromtimestamp(t0, z).date()), fine, tz_name)
            if tt:
                primi.append(tt[0]["giorno"])
                lo, hi = min(tt, key=lambda x: x["min"]), max(tt, key=lambda x: x["max"])
                for chi, x, k, nome in (("freddo", lo, "min", "minima più bassa"), ("caldo", hi, "max", "massima più alta")):
                    if r.tema in ("tutto", chi) and (len(tt) >= 5 or r.tema == chi):
                        out["estremi"].append({"giorno": x["giorno"], "testo": "temperatura esterna, %s: %s con %s °C" % (
                            nome, cs._nome_giorno(x["giorno"]), cs.num(x[k]))})
    out["dati_dal"] = min(primi) if primi else None
    if r.tema in ("tutto", "eventi"):
        scelti = [e for e in EVENTI if r.tema == "tutto" or e["chiave"] in r.eventi]
        cp = series.checkpoint("logbook", "*", scope=scope)
        limite = _dt.datetime(oggi.year, oggi.month, oggi.day, tzinfo=z).timestamp() if fine is None or fine == oggi - G(days=1) \
            else day_window(fine, tz_name).end
        if r.oggi and cp and cp > limite:
            limite = min(cp, now_ts)
            out["oggi"] = _dt.datetime.fromtimestamp(limite, z).strftime("%H:%M")
        trovati = _eventi(rd, scelti, r.da, limite, tz_name, now_ts)
        for e in scelti:
            t = trovati.get(e["chiave"], {"dal": None, "giorni": {}, "n": 0})
            out["eventi"].append(dict(t, chiave=e["chiave"], nome=e["nome"], nota=e.get("nota")))
            if r.tema == "tutto" and e.get("notevole"):
                # su un periodo lungo un evento frequente coprirebbe tutto il resto: conta solo il giorno peggiore
                lungo = fine is not None and (fine - r.da).days >= 8
                picco = max(t["giorni"].items(), key=lambda x: len(x[1]), default=(None, []))
                for g, ore in ([picco] if lungo and len(picco[1]) >= 3 else () if lungo else t["giorni"].items()):
                    if len(ore) >= e["notevole"]:
                        out["fatti"].append({"giorno": g, "voce": e["chiave"], "forza": 1.0 + len(ore) / 4.0,
                                             "testo": "%s%s: %s (%s)" % (
                                                 "giorno con più interventi, " if lungo else "", e["nome"], _volte(len(ore)), ", ".join(ore))})
    out["nessun_dato"] = r.tema != "blackout" and not out["confronto"] and not out["dati_dal"] and not any(e["n"] for e in out["eventi"]) and bool(fine) \
        and not any(e["dal"] and e["dal"] <= fine.isoformat() for e in out["eventi"])
    tutti = sorted(out["fatti"], key=lambda f: -f["forza"])
    out["altri"] = max(0, len(tutti) - MAX_FATTI)
    out["fatti"] = sorted(tutti[:MAX_FATTI], key=lambda f: (f["giorno"], f["voce"]))
    return out


# --------------------------------------------------------------------------- testo per il modello
def _volte(n):
    return "1 volta" if n == 1 else "%d volte" % n


def rendi(d):
    da, a = d["da"], d["a"]
    vero = max(da, d["dati_dal"]) if d["dati_dal"] else da
    if d["tema"] == "eventi" and da == INIZIO.isoformat():
        periodo = "da quando ogni evento è registrato"
    elif a is None:
        periodo = "solo oggi"
    elif vero == a or da == a:
        periodo = cs._nome_giorno(a)
    else:
        periodo = "da %s a %s" % (cs._nome_giorno(vero), cs._nome_giorno(a))
    if d["tema"] == "blackout":
        return ("DATI STORICI DAL DIARIO DI CASA. Le interruzioni di corrente NON sono registrate in modo affidabile: il contatore a "
                "volte si scollega per un minuto e sembra un blackout. Quindi non si sa se e quando ce ne sono state: dillo, senza "
                "affermare ne' escludere nulla.")
    if d["nessun_dato"]:
        return ("DATI STORICI DAL DIARIO DI CASA. Periodo chiesto: da %s a %s. NON c'è nessun dato in archivio per questo periodo: la "
                "registrazione è cominciata dopo. Non si sa che cosa sia successo: dillo, e non dire che è "
                "andato tutto normale." % (cs._nome_giorno(da), cs._nome_giorno(a)))
    if d["tema"] == "perche":
        return "\n".join(["DATI STORICI DAL DIARIO DI CASA per %s. La causa NON è registrata: ci sono solo questi numeri." % cs._nome_giorno(da)]
                         + ["- %s." % x for x in d["confronto"]]
                         + ["Il gas è una stima calcolata SOLO dal tempo in cui la caldaia scalda la casa: forno, fornelli e acqua calda non "
                            "entrano nel numero e non possono spiegarlo. Se sale, vuol dire che il riscaldamento è rimasto acceso più a lungo."])
    righe = ["DATI STORICI DAL DIARIO DI CASA richiesti in questo messaggio, calcolati adesso dal codice sull'archivio.",
             "Periodo: %s%s." % (periodo, "; per gli eventi anche oggi, fino alle %s" % d["oggi"] if d["oggi"] else "")]
    if d["seguito"]:
        righe.append("L'utente continua la domanda di prima e chiede QUANDO è successo: %s. Non chiedere a che cosa si riferisce: "
                     "rispondi con i giorni e gli orari qui sotto." % ", ".join(e["nome"] for e in d["eventi"]))
    if d["dati_dal"] and da != INIZIO.isoformat() and d["dati_dal"] > da:
        righe.append("I dati cominciano da %s: di prima non c'è nulla, dillo." % cs._nome_giorno(d["dati_dal"]))
    if d["tema"] == "tutto":
        righe.append("\nFatti notevoli, in ordine di data:")
        righe += ["- %s: %s." % (cs._nome_giorno(f["giorno"]), f["testo"]) for f in d["fatti"]] or [
            "- nessuno: in questo periodo niente è uscito dal solito. Dillo così."]
        if d["altri"]:
            righe.append("- (altri %d fatti meno importanti non elencati)" % d["altri"])
    if d["estremi"]:
        righe.append("\nEstremi del periodo:")
        righe += ["- %s." % x["testo"] for x in d["estremi"]]
    if d["eventi"]:
        righe.append("\nEventi contati nel periodo:")
        for e in d["eventi"]:
            if not e["dal"]:
                righe.append("- %s: mai registrato." % e["nome"]); continue
            if a and e["dal"] > a and not e["n"]:
                righe.append("- %s: non si sa, è registrato solo %s." % (e["nome"], _dal(e["dal"]))); continue
            r = "- %s: %s" % (e["nome"], _volte(e["n"]) if e["n"] else "nessuna volta")
            if d["tema"] == "eventi" and d["conta"] and e["n"]:
                g = max(e["giorni"])
                r = "- TOTALE %s: %d (è il numero da dire, già contato). L'ultima volta: %s alle %s" % (
                    e["nome"], e["n"], cs._nome_giorno(g), e["giorni"][g][-1])
            elif d["tema"] == "eventi" and e["giorni"]:
                gg = sorted(e["giorni"])[-MAX_GIORNI_EVENTO:]
                r += "%s: %s" % (" (qui solo gli ultimi %d giorni in cui è capitato)" % len(gg) if len(e["giorni"]) > len(gg) else "",
                                 "; ".join("%s alle %s" % (cs._nome_giorno(g), ", ".join(e["giorni"][g])) for g in gg))
            if e["dal"] > da:
                r += ". La registrazione è cominciata %s: i giorni prima non sono contati" % _dal(e["dal"]).replace("dall'", "l'").replace("dal ", "il ")
            righe.append(r + "." + (" Nota: %s." % e["nota"] if e.get("nota") else ""))
    righe.append("\nLimiti:")
    if any(f["voce"] == "gas" for f in d["fatti"]) or any(x["testo"].startswith("gas") for x in d["estremi"]):
        righe.append("- il gas è una stima;")
    if any("temperatura esterna" in x["testo"] for x in d["estremi"]):
        righe.append("- la temperatura esterna viene dal servizio meteo;")
    if d["tema"] == "tutto":
        righe.append("- le interruzioni di corrente non sono registrate in modo affidabile;")
    righe.append("- ci sono solo le cose misurate in casa: la vita della famiglia e le cause dei fatti non sono registrate.")
    return "\n".join(righe)


# --------------------------------------------------------------------------- verifica di una risposta
_NUM = re.compile(r"(?<![\w.,/:])(\d+(?:[.,]\d+)?)(?![\d:]|[.,]\d)|\b(\d{1,2}:\d\d)\b")


def verifica(risposta, blocco):
    """[(valore, esito, riga)]: ``corretto`` | ``sconosciuto`` | ``giorno_errato`` (numero vero, data di un altro fatto)."""
    data = re.compile(r"\b(\d{1,2})\s+(%s)\b" % "|".join(MESI), re.I)
    nn = lambda t: {round(float(x.replace(",", ".")), 1) for x in re.findall(r"(?<![\d:])\d+(?:[.,]\d+)?(?![\d:])", data.sub(" ", t))} | set(re.findall(r"\b\d\d:\d\d\b", t))
    pezzi = [p for r in blocco.splitlines() for p in r.split(";")]
    out = []
    for riga in re.split(r"\n|(?<=[.!?])\s", risposta.replace("*", "")):
        date = {(int(g), m.lower()) for g, m in data.findall(riga)}
        senza = re.sub(r"\b20\d\d\b", " ", data.sub(" ", riga))     # ogni numero conta, anche senza unità
        senza = re.sub(r"\b(?:il|dal|del|al|l'|dall') ?(\d{1,2})\b(?![.,:]\d)", lambda m: " " if any(int(m.group(1)) == int(g) for g, _ in data.findall(blocco)) else m.group(0), senza)
        for m in _NUM.finditer(senza):
            v = m.group(2).zfill(5) if m.group(2) else round(float(m.group(1).replace(",", ".")), 1)
            dove = [p for p in pezzi if v in nn(p)]
            if not dove:
                esito = "sconosciuto"
            elif len(date) == 1 and all(data.search(p) for p in dove) and not any(
                    date & {(int(g), x.lower()) for g, x in data.findall(p)} for p in dove):
                esito = "giorno_errato"
            else:
                esito = "corretto"
            out.append((v, esito, riga.strip()[:160]))
    return out
