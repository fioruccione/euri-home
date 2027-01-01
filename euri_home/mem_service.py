#!/usr/bin/env python3
"""euri-mem — micro-servizio di memoria conversazionale (M1).

Confine architetturale: gira sotto il venv Python 3.12 (lo store richiede >=3.10),
mentre il servizio del telefono (``euri_service.py``) è stdlib 3.8. I due dialogano
via HTTP **solo su 127.0.0.1** (mai esposto in LAN).

Responsabilità (M1, deliberatamente minime):
  - ``POST /turn``    appende UN turno verbatim (``turns``), append-only e **idempotente**
                      sul ``turn_ref`` (§14.1: il verbatim non si riscrive né si duplica);
  - ``GET  /capsule`` ricostruisce la capsule di continuità dell'attore (sola lettura),
                      con la **privacy multiutente applicata** da ``costruisci_capsule``;
  - ``GET  /health``  stato.

Invarianti rispettati:
  - scrive **solo** ``turns``; nessuna ``memory``/``evidence``, nessuna policy epistemica;
  - l'**identità dell'attore** arriva dal chiamante autenticato (euri_service), mai dal
    client/telefono; qui è un semplice campo, non negoziabile dal browser;
  - Home Assistant resta fuori (nessun accesso), Dream Engine disattivato.

Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import http.client
import json
import os
import sqlite3
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlparse
from zoneinfo import ZoneInfo

# --- repo sul path (come la cli: si esegue dalla radice del repo) ---------------
REPO = os.environ.get("EURI_HOME_REPO", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from euri_core.contracts import Turn                     # noqa: E402
from euri_core.continuity import costruisci_capsule      # noqa: E402
from euri_core.recall import recupera                    # noqa: E402
from euri_core.ricerca_it import aggiungi_sinonimi, chiede_un_ricordo  # noqa: E402
from euri_core.scope import home_scope                   # noqa: E402
from euri_home import casa                               # noqa: E402
from euri_home.analyses import bilancio as bl            # noqa: E402
from euri_home.analyses import consumi as cs             # noqa: E402
from euri_home.analyses import diario as dr             # noqa: E402
from euri_home.analyses import intenti as it            # noqa: E402
from euri_home.analyses import seguito as sg             # noqa: E402
from euri_home.analyses import series_query as sq        # noqa: E402
from euri_home.ricordi import Ricordi, cliente             # noqa: E402
from euri_home.catalog import load_catalog               # noqa: E402
from euri_home.store_series import SeriesStore           # noqa: E402
from euri_home.store_sqlite import SQLiteMemoryStore     # noqa: E402

HOST = "127.0.0.1"                                        # SOLO localhost, mai in LAN
PORT = int(os.environ.get("EURI_MEM_PORT", "8810"))
DATI = os.environ.get("EURI_DATI", os.path.join(REPO, "dati"))
SENSORS = os.environ.get("EURI_SENSORS") or str(casa.sensori())

SCOPE = home_scope()
_STORE_LOCK = threading.Lock()                           # serializza l'accesso allo store
STORE: SQLiteMemoryStore = None  # type: ignore
SERIES: SeriesStore = None  # type: ignore
CATALOG = None
# M3 (fatti dalle conversazioni): spenta se non richiesta esplicitamente.
M3_ON = os.environ.get("EURI_M3", "0") == "1"
M3_LLM = os.environ.get("EURI_M3_LLM", "http://127.0.0.1:8081")
FAMIGLIA = tuple(casa.CASA["famiglia"])
NOMI = casa.CASA["nomi"]                                  # profilo -> nome di chi lo usa
RICORDI: Ricordi = None  # type: ignore
aggiungi_sinonimi(casa.CASA["sinonimi"])                  # «mia moglie» e il suo nome sono la stessa persona

# Piu' di quanti ne entrano nel prompt: chi lo compone scarta prima quelli gia' nella conversazione.
CAP_VERBATIM = 14
_VALID_ROLES = ("user", "assistant")


def _testimonianza(role, text):
    """Chi chiede «te l'ho gia' spiegato, vero?» non sta raccontando: la domanda resta in archivio com'e', ma non prova che se ne
    sia parlato. Si decide una volta sola, quando il messaggio arriva, e si conserva in ``trusted``; dopo nessuno rilegge la frase."""
    return role == "user" and it.memoria(text) is None


def _append_turn(actor, session_id, role, text, turn_ref):
    """Append idempotente con piccolo retry sui lock SQLite (ingest condivide il file)."""
    turn = Turn(
        ref=turn_ref,
        scope=SCOPE,
        role=role,
        actor=actor,
        raw_text=text,
        observed_at=0.0,                 # lo store mette l'ora di adesso
        trusted=_testimonianza(role, text),   # l'umano autenticato è una fonte; il modello no
        conversation_id=session_id or "",
    )
    last = None
    for _ in range(4):
        try:
            with _STORE_LOCK:
                return STORE.append_turn(turn, scope=SCOPE)
        except sqlite3.OperationalError as e:            # database is locked (ingest in corso)
            last = e
            time.sleep(0.2)
    raise last  # type: ignore


def _append_scambio(actor, session_id, turni):
    """Domanda e risposta insieme, o nessuna delle due. Ripetibile: i riferimenti sono stabili."""
    pronti = [Turn(ref=str(t["turn_ref"]), scope=SCOPE, role=t["role"], actor=actor, raw_text=str(t["text"]),
                   observed_at=float(t.get("quando") or 0.0), trusted=_testimonianza(t["role"], str(t["text"])),
                   conversation_id=session_id) for t in turni]
    last = None
    for _ in range(4):
        try:
            with _STORE_LOCK, STORE.insieme(scope=SCOPE):
                return [STORE.append_turn(t, scope=SCOPE) for t in pronti]
        except sqlite3.OperationalError as e:            # database is locked (ingest in corso)
            last = e
            time.sleep(0.2)
    raise last  # type: ignore


def _senza_superati(turni, superati):
    """Toglie i messaggi di un ricordo rifiutato o corretto, con la risposta che li ripete."""
    fuori, salta = [], False
    for t in turni:
        if t.role == "user":
            salta = t.turn_ref in superati
        if not salta:
            fuori.append(t)
    return fuori


def _capsule(actor):
    with _STORE_LOCK:
        cap = costruisci_capsule(STORE, scope=SCOPE, actor=actor)
        superati = RICORDI.turni_superati(actor) if M3_ON else set()
    return {
        "scope": cap.scope,
        "actor": cap.actor,
        "session_id": cap.session_id,
        "turni": [
            {"role": t.role, "actor": t.actor, "text": t.text,
             "turn_ref": t.turn_ref, "restored": t.restored, "quando": t.quando, "testimone": t.testimone}
            for t in _senza_superati(cap.turni, superati)
        ],
    }


def _recall(actor, query):
    """Recupero dual-channel (M2) in sola lettura. Con memories=0 il canale A è vuoto e
    resta il canale verbatim (turni rilevanti di conversazioni precedenti)."""
    with _STORE_LOCK:
        rec = recupera(STORE, scope=SCOPE, actor=actor, query=query, cap_verbatim=CAP_VERBATIM)
        superati = RICORDI.turni_superati(actor) if M3_ON else set()
        impegni = RICORDI.impegni(actor) if M3_ON else []
    vicini = {i["id"] for i in impegni}
    return {
        "impegni": impegni,
        "scope": rec.scope, "actor": rec.actor, "query": rec.query,
        "chiede_ricordo": chiede_un_ricordo(query), "knowledge_gap": rec.knowledge_gap, "solo_deduzione": rec.solo_deduzione,
        "fatti": [
            {"id": f.id, "testo": f.testo, "provenienza": f.provenienza, "stato": f.stato,
             "quando": f.quando, "modality": f.modality, "fonte_turno": f.fonte_turno}
            for f in rec.fatti if f.stato != "da_verificare" and f.id not in vicini     # prima la persona conferma
        ],
        "verbatim": [
            {"turn_ref": v.turn_ref, "testo": v.testo, "chi": v.chi, "stato": v.stato,
             "provenienza": v.provenienza, "quando": v.quando, "quando_ts": v.quando_ts,
             "locator": v.locator}
            for v in rec.verbatim if v.turn_ref not in superati
        ],
    }


def _fmt(v, dec=1):
    return "n.d." if v is None else ("%.*f" % (dec, v)).replace(".", ",")


def _data(iso):
    """'2026-12-18T18:05:..' -> '18/12/2026 18:05'."""
    return "%s/%s/%s %s" % (iso[8:10], iso[5:7], iso[:4], iso[11:16]) if len(iso) >= 16 else "?"


#: "mattina" -> "mattina (6-12)": senza gli orari il modello se li inventa
_FASCIA = {n: "%s (%d-%d)" % (n, a, b) for n, a, b in sq.FASCE}


def _riga_temp(z, t):
    return ("- %s, temperatura rilevata da: %s. Media %s°C, minima %s°C, massima %s°C [misura]; "
            "copertura %d%%." % (z["nome"], t.get("provenienza", "n.d."), _fmt(t["media"]["valore"]),
                                 _fmt(t["minimo"]["valore"]), _fmt(t["massimo"]["valore"]),
                                 round(t["copertura"] * 100)))


def _piu_oggi(n):
    return "solo la giornata in corso" if n == 0 else "%s più la giornata in corso" % ("1 giorno intero" if n == 1 else "%d giorni interi" % n)


def _rendi_blocco(dati):
    """Rende il risultato strutturato in un blocco testuale per il prompt: una sezione per
    ambiente e il nome dell'ambiente ripetuto su ogni riga, così ogni valore resta legato alla
    sua entità. Etichette [misura]/[deduzione] e copertura; niente giudizi di merito."""
    ris = dati.get("risultati", [])
    if not ris:
        return None
    iv = dati.get("intervallo", {})
    risc = dati.get("metrica") == "riscaldamento"
    righe = ["DATI STORICI richiesti in questo messaggio, calcolati adesso dal codice sulle letture "
             "registrate in archivio.",
             "Periodo%s: dal %s al %s (%s)." % (
                 " (la notte)" if dati.get("periodo") == "notte" else "", _data(iv.get("da", "")),
                 _data(iv.get("a", "")), _piu_oggi(iv["giorni_interi_piu_oggi"])
                 if iv.get("giorni_interi_piu_oggi") is not None else "%s ore" % iv.get("ore") if (iv.get("giorni") or 0) < 1.5
                 else "%s giorni" % _fmt(iv["giorni"], 0)),
             "Ambienti analizzati: %s. Ogni valore appartiene solo all'ambiente scritto sulla sua "
             "riga." % ", ".join(z.get("nome", "?") for z in ris)]
    if iv.get("dati_incompleti"):
        righe.insert(2, "DATI INCOMPLETI: l'archivio arriva solo alle %s del %s. Di quello che è successo "
                        "dopo non c'è ancora nessuna lettura: dillo." % (
                            iv["a"][11:16], _data(iv["a"])[:10]))
    valvole = False
    for z in ris:
        nome = z.get("nome")
        righe.append("\n[%s]" % str(nome).upper())
        if not z.get("disponibile", True):
            righe.append("- %s: dati non disponibili (%s)%s." % (nome, z.get("motivo"), "; le letture cominciano dal " + _data(z["dati_dal"] + "T00:00")[:10]
                                                                 if z.get("dati_dal") else ""))
            continue
        if z.get("dati_dal"):
            righe.append("- %s: le letture cominciano dal %s, prima non si sa: dillo." % (nome, _data(z["dati_dal"] + "T00:00")[:10]))
        if not risc:
            righe.append(_riga_temp(z, z))
            if z.get("fasce"):
                righe.append("- %s, temperatura media per fascia oraria: %s [misura]." % (
                    nome, "; ".join("%s %s°C" % (_FASCIA[n], _fmt(f["media"])) for n, f in z["fasce"].items())))
            continue
        tmp = z.get("temperatura") or {}
        testa = "valvola" in tmp.get("provenienza", "")
        valvole = valvole or testa
        if tmp.get("media"):
            righe.append(_riga_temp(z, tmp))
        righe.append("- %s, setpoint (temperatura impostata): medio %s°C [misura]; impostazione cambiata %d volte "
                     "da una persona o da un programma (cambi di impostazione, non accensioni); copertura %d%%." % (nome, _fmt(z["setpoint_medio"]["valore"]),
                                                   z["cambi_setpoint"],
                                                   round(z["copertura"]["setpoint"] * 100)))
        st = z["superamento_target"]
        righe.append("- %s, temperatura rilevata%s: sopra il setpoint per %s ore, sotto il setpoint per %s ore, "
                     "su %d ore confrontate [deduzione]." % (
                         nome, " sulla testa della valvola" if testa else "",
                         _fmt(st["ore_sopra"]["valore"], 0), _fmt(st["ore_sotto"]["valore"], 0),
                         st["confronti"]))
        if z.get("fasce"):
            for n, f in z["fasce"].items():
                righe.append("- %s, fascia %s: temperatura rilevata media %s°C [misura], setpoint medio "
                             "%s°C [misura], %d ore sopra e %d ore sotto il setpoint su %d [deduzione]."
                             % (nome, _FASCIA[n], _fmt(f["temperatura_media"]),
                                _fmt(f["setpoint_medio"]), f["ore_sopra_target"],
                                f["ore_sotto_target"], f["confronti"]))
        rc = z["richiesta_calore"]
        if rc["natura"] == "misura":
            righe.append("- %s, richiesta di calore: %s ore [misura: hvac_action]." % (
                nome, _fmt(rc["valore"], 1)))
        else:
            righe.append("- %s, richiesta di calore: stimata %s ore [deduzione: non è stata misurata%s]."
                         % (nome, _fmt(rc["valore"], 0),
                            "; stima poco affidabile perché la testa della valvola è scaldata dal "
                            "radiatore" if testa else ""))
    righe.append("\nLimiti di questa analisi:")
    if risc:
        if any(z.get("richiesta_calore", {}).get("natura") == "deduzione" for z in ris):
            righe.append("- accensioni, spegnimenti e durata del riscaldamento non sono registrati: "
                         "non se ne conoscono orari ne' minuti;")
        if valvole:
            righe.append("- la testa della valvola non misura la temperatura ambiente della camera: "
                         "essere sopra il setpoint lì non dimostra che la stanza fosse troppo calda;")
        righe.append("- le esigenze di chi vive in casa in ogni fascia non sono note, quindi non si "
                     "può dire se il riscaldamento sia stato utile, inutile o eccessivo.")
    else:
        righe.append("- sono valori riassuntivi dell'intero periodo, non un elenco giorno per giorno;")
        righe.append("- setpoint e ore di riscaldamento non fanno parte di questa analisi.")
    return "\n".join(righe)


def _capacita():
    """Capacità storiche REALI in questo momento: nel catalogo, e con almeno un valore in archivio."""
    if CATALOG is None:
        return {}
    zone = sq.ZONE.values()
    voluti = {z.temp[1] for z in zone} | {z.climate for z in zone if z.climate} | {v.ruolo for v in cs.VOCI.values()}
    trovati = [e for e in map(CATALOG.by_role, sorted(voluti)) if e is not None]
    with _STORE_LOCK:
        pieni = {e.role for e in trovati if SERIES.ha_dati(e.id, scope=SCOPE)}
    temp = [z for z in zone if z.temp[1] in pieni]
    return {"temperatura": [z.nome for z in temp],
            "riscaldamento": [z.nome for z in zone if z.climate in pieni],
            "valvole": any(z.temp[0] == "climate_attr" or "valvola" in z.temp[1] for z in temp),
            "consumi": [v.nome for v in cs.VOCI.values() if v.ruolo in pieni and not cs.assente(v.chiave)],
            "diario": [e["nome"] for e in dr.EVENTI]}


INTENTO_URL = os.environ.get("EURI_INTENTO_URL", "")       # vuoto = solo regole, nessuna domanda al modello
INTENTO_TEMPO = float(os.environ.get("EURI_INTENTO_TEMPO", "2.5"))


def _significato(testo, argomento=None, prima="", tema=None):
    """Seconda opinione sul significato: "si" | "no" | "non disponibile". Il modello sceglie solo se guardare il
    diario; periodo e numeri restano del codice. Se non risponde in fretta si va avanti come senza."""
    try:
        u = urlparse(INTENTO_URL)
        c = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=INTENTO_TEMPO)
        try:
            c.request("GET", "/intento?" + urlencode(dict({"testo": testo[:600]}, **({"argomento": argomento, "prima": prima[:300]} if argomento else {"tema": tema} if tema else {}))))
            r = c.getresponse(); o = json.loads(r.read() or b"{}")
        finally:
            c.close()
        return {"SI": "si", "NO": "no"}.get(o.get("intento"), "non disponibile")
    except (OSError, ValueError, http.client.HTTPException):
        return "non disponibile"


def _percorso(testo, ris):
    """Che cosa ha deciso il codice, senza il testo di nessuno: serve a capire dopo perché Euri ha risposto così."""
    d = ris.get("dati") if isinstance(ris.get("dati"), dict) else {}
    p = {"via": ris.get("metrica") or "conversazione", "regola": d.get("regola"), "tema": d.get("tema"),
         "significato": ris.get("significato"), "seguito": ris.get("seguito"), "richiesta": ris.get("richiesta"), "da": d.get("da"), "a": d.get("a"), "blocco": len(ris.get("blocco") or "")}
    if ris.get("metrica") == "diario":
        p.update(dati_dal=d.get("dati_dal"), fatti=len(d["fatti"]), estremi=len(d["estremi"]), eventi=len(d["eventi"]))
    letto = it.leggi(testo, dr._NOTE)
    p.update(concetti=sorted(letto.concetti), ignote=len(letto.ignote))
    return {k: v for k, v in p.items() if v is not None}


_PERCHE_NO = {"INESISTENTE": "la data indicata non esiste nel calendario", "ROVESCIATO": "la fine del periodo indicato viene prima dell'inizio",
              "NON_CAPITO": "non e' chiaro quanto deve essere lungo", "PIU_PERIODI": "sono nominati piu' periodi diversi, e se ne puo' analizzare uno per volta",
              "OLTRE_LIMITE": "e' piu' lungo di quanto si puo' calcolare (al massimo %d giorni)", "NON_SUPPORTATO": "questi dati si leggono a giorni interi, non a ore"}


def _senza_periodo(irrisolto):
    """Il periodo e' stato chiesto ma non si puo' usare: lo si dice, senza calcolarne un altro."""
    m = _PERCHE_NO[irrisolto.motivo]
    return {"riconosciuto": True, "commento": False, "metrica": "periodo", "zone": [], "dati": {"irrisolto": irrisolto.motivo}, "capacita": _capacita(),
            "blocco": "PERIODO CHIESTO NON UTILIZZABILE: %s. Nessun dato e' stato cercato." % (m % irrisolto.limite if "%d" in m else m)}


def _diario(richiesta, adesso):
    if richiesta.irrisolto:
        return _senza_periodo(richiesta.irrisolto)
    with _STORE_LOCK:
        dati = dr.esegui(SERIES, CATALOG, SCOPE, richiesta, adesso)
    return {"riconosciuto": True, "commento": False, "metrica": "diario", "zone": [], "anche_adesso": richiesta.generica,
            "blocco": dr.rendi(dati), "dati": dati, "capacita": _capacita()}


def _bilancio(richiesta, adesso):
    with _STORE_LOCK:
        dati = bl.esegui(SERIES, CATALOG, SCOPE, richiesta, adesso)
    return {"riconosciuto": True, "commento": False, "metrica": "diario", "zone": [], "blocco": bl.rendi(dati), "dati": dati, "capacita": _capacita()}


def _dati_dal(voci):
    """Primo giorno in archivio per queste voci."""
    if not voci:
        return None
    ids = [e.id for e in (CATALOG.by_role(cs.VOCI[v].ruolo) for v in voci) if e is not None]
    with _STORE_LOCK:
        primi = [SERIES._conn.execute("SELECT min(start_ts) FROM samples_hourly WHERE entity_id = ? AND scope = ?", (i, SCOPE.value)).fetchone()[0] for i in ids]
    return min((datetime.fromtimestamp(p, ZoneInfo(sq.ROME)).date() for p in primi if p is not None), default=None)


def _dati_seguito(r, significato=None):
    """I dati per chi prosegue o corregge un discorso, senza ripeterne l'argomento."""
    if r.irrisolto:
        return _senza_periodo(r.irrisolto)
    consumi = isinstance(r, cs.RichiestaConsumi)
    with _STORE_LOCK:
        dati = cs.esegui(SERIES, CATALOG, SCOPE, r, time.time()) if consumi else sq.esegui(SERIES, CATALOG, SCOPE, r)
        # "e domenica?": che il 27 fosse domenica lo dice il codice, non lo deve calcolare il modello
        giorni = [r.da, max(r.da, r.a)] if consumi else [datetime.fromtimestamp(t, ZoneInfo(sq.ROME)).date() for t in (r.da, r.a - 1)]
    nomi = [cs._nome_giorno(g.isoformat()) for g in giorni]
    quando = "Giorni a cui si riferisce il messaggio: %s.\n" % (nomi[0] if nomi[0] == nomi[1] else "da %s a %s" % tuple(nomi))
    return {"riconosciuto": True, "seguito": True, "significato": significato, "commento": False, "metrica": "consumi" if consumi else r.metrica,
            "zone": [] if consumi else list(r.zone), "blocco": quando + (cs.rendi(dati) if consumi else _rendi_blocco(dati)), "dati": dati, "capacita": _capacita()}


def _prosegue(testo, corso, adesso, prima, racconto):
    """Una frase breve che non dice di che cosa parla: l'argomento lo sa il codice, se chiede quei dati lo dice il modello."""
    sicuro = sg.evidente(testo, corso, adesso)
    significato = None if sicuro else _significato(testo, corso.nome, prima) if INTENTO_URL else None
    no = {"riconosciuto": False, "capacita": _capacita(), "significato": significato, "richiesta": "altro", "racconto": racconto, "domanda_capacita": False}
    if not sicuro and significato != "si":
        return no
    r = sg.richiesta(testo, corso, adesso, _dati_dal(corso.voci))
    return _dati_seguito(r, significato) if r else no


def _argomento(testo, prima):
    """Di che cosa si sta parlando, anche quando non si chiedono dati: serve a dire a Euri che cosa puo' vedere."""
    if CATALOG is None:
        return None
    a = sg.nominato(testo) or sg.in_corso(prima, time.time())
    return {"nome": a.nome, "consumi": bool(a.voci)} if a else None


def _serie(testo, prima=()):
    """Percorso A: riconosce una richiesta storica, la calcola e rende blocco + contratto."""
    if CATALOG is None:
        return {"riconosciuto": False, "capacita": {}}
    adesso = time.time()
    if it.memoria(testo) == "pura":               # che cosa ci siamo detti, o da dove lo sai: la risposta non sta nell'archivio della casa
        return {"riconosciuto": False, "capacita": _capacita(), "richiesta": "ricordo", "racconto": False, "domanda_capacita": False}
    testo = it.senza_premessa(testo)
    periodo = dr.ha_periodo(testo, adesso)
    if it.di_regola(testo) and not periodo:       # come funziona, o un caso immaginato: non si cerca nell'archivio
        return {"riconosciuto": False, "capacita": _capacita(), "richiesta": "ragionamento", "racconto": False, "domanda_capacita": False}
    detto, testo = testo, sg.senza_esclusi(testo)               # "non del riscaldamento" non e' una richiesta sul riscaldamento
    if testo != detto and prima:
        corretta = sg.correzione(detto, prima, adesso, _dati_dal(getattr(sg.nominato(detto), "voci", ())))
        if corretta is not None:
            return _dati_seguito(corretta)
    fatti = dr.riconosci(testo, adesso, prima=tuple(prima))
    if fatti is not None:
        return _diario(fatti, adesso)
    req, con = sq.riconosci(testo, adesso), cs.riconosci(testo, adesso, prima=tuple(prima))
    for r in (con, req):
        if r is not None and r.irrisolto:
            return _senza_periodo(r.irrisolto)
    # "quanto gas ha usato la caldaia?" è una domanda sui consumi, non sui termostati. Se invece si
    # chiedono le temperature e i consumi sono nominati di passaggio, vale l'analisi delle temperature.
    if con is not None and not (req is not None and req.metrica == "temperatura") \
            and not (req is not None and cs.di_passaggio(testo)):
        with _STORE_LOCK:
            dati = cs.esegui(SERIES, CATALOG, SCOPE, con, adesso)
        return {"riconosciuto": True, "commento": con.commento, "metrica": "consumi", "zone": [],
                "blocco": cs.rendi(dati), "dati": dati, "capacita": _capacita()}
    if req is None:
        # "ci sono stati problemi col riscaldamento a dicembre?": nessuna analisi la copre, il diario sì
        fatti = dr.riconosci(testo, adesso, prima=tuple(prima), anche_tecnico=True)
        if fatti is not None:
            return _diario(fatti, adesso)
        racconto, capacita = sq.e_un_commento(testo), sq.e_domanda_di_capacita(testo)
        richiesta = it.tipo(testo, periodo, dr._NOTE)
        notte = bl.riconosci(testo, adesso) if not racconto and not capacita and not richiesta else None
        if notte and notte.sicura:
            return _bilancio(notte, adesso)
        corso = sg.in_corso(prima, adesso) if prima else None
        if not capacita and not richiesta and sg.possibile(testo, corso, adesso):
            return _prosegue(testo, corso, adesso, prima[-1], racconto)
        forse = dr.dubbio(testo, adesso) if INTENTO_URL and not racconto and not capacita and not richiesta else None
        significato = (_significato(testo, tema="notte") if notte else _significato(testo)) if forse or notte and INTENTO_URL else None
        if significato == "si":
            return dict(_bilancio(notte, adesso) if notte else _diario(forse, adesso), significato=significato)
        return {"riconosciuto": False, "capacita": _capacita(), "significato": significato, "richiesta": richiesta or "altro",
                "racconto": racconto, "domanda_capacita": capacita}
    with _STORE_LOCK:
        dati = sq.esegui(SERIES, CATALOG, SCOPE, req)
    blocco = _rendi_blocco(dati)
    return {"riconosciuto": True, "commento": req.commento, "metrica": req.metrica, "zone": list(req.zone),
            "blocco": blocco, "dati": dati, "capacita": _capacita()}


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):           # silenzioso (log propri)
        pass

    def _json(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass

    def _read_json(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        if not n:
            return {}
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        p = urlparse(self.path)
        if p.path == "/health":
            return self._json(200, {"ok": True, "scope": SCOPE.value, "dati": DATI})
        if p.path == "/capsule":
            q = parse_qs(p.query)
            actor = (q.get("actor", [""])[0] or "").strip()
            if not actor:
                return self._json(400, {"error": "actor obbligatorio"})
            try:
                return self._json(200, _capsule(actor))
            except Exception as e:
                sys.stderr.write("[euri-mem] capsule errore: %s\n" % e)
                return self._json(500, {"error": str(e)})
        if p.path == "/recall":
            q = parse_qs(p.query)
            actor = (q.get("actor", [""])[0] or "").strip()
            query = (q.get("query", [""])[0] or "").strip()
            if not actor:
                return self._json(400, {"error": "actor obbligatorio"})
            if not query:
                return self._json(200, {"scope": SCOPE.value, "actor": actor, "query": "",
                                        "knowledge_gap": True, "solo_deduzione": False,
                                        "fatti": [], "verbatim": []})
            try:
                return self._json(200, _recall(actor, query))
            except Exception as e:
                sys.stderr.write("[euri-mem] recall errore: %s\n" % e)
                return self._json(500, {"error": str(e)})
        if p.path == "/ricordi" and M3_ON:
            actor = (parse_qs(p.query).get("actor", [""])[0] or "").strip()
            if not actor:
                return self._json(400, {"error": "actor obbligatorio"})
            with _STORE_LOCK:
                return self._json(200, RICORDI.elenco(actor))
        if p.path == "/serie":
            q = parse_qs(p.query)
            testo = (q.get("testo", [""])[0] or "").strip()
            if not testo:
                return self._json(200, {"riconosciuto": False})
            try:
                ris = _serie(testo, q.get("prima", [])[-3:])
                m = it.memoria(testo)
                return self._json(200, dict(ris, memoria=m, argomento=_argomento(testo, q.get("prima", [])[-3:]), percorso=dict(_percorso(testo, ris), **({"memoria": m} if m else {}))))
            except Exception as e:
                sys.stderr.write("[euri-mem] serie errore: %s\n" % e)
                return self._json(500, {"error": str(e)})
        return self._json(404, {"error": "not found"})

    def _ricordi(self):
        """Decisioni della persona sui propri ricordi (l'attore lo mette il servizio autenticato)."""
        try:
            d = self._read_json(); actor = str(d.get("actor") or "").strip(); mid = str(d.get("id") or "")
            if not actor:
                return self._json(400, {"error": "actor obbligatorio"})
            with _STORE_LOCK:
                azione = d.get("azione")
                if azione == "cerca":
                    RICORDI.cerca(actor, NOMI.get(actor) or str(d.get("nome") or actor).capitalize())
                elif azione == "conferma":
                    RICORDI.conferma(actor, mid)
                elif azione == "correggi":
                    RICORDI.correggi(actor, mid, str(d.get("testo") or ""), str(d.get("giorno") or ""), None if d.get("ora") is None else str(d["ora"]))
                elif azione == "rifiuta":
                    RICORDI.rifiuta(actor, mid)
                else:
                    return self._json(400, {"error": "azione sconosciuta"})
                # i riferimenti servono al servizio web per toglierli dalla conversazione aperta
                return self._json(200, dict(RICORDI.elenco(actor), turni_superati=sorted(RICORDI.turni_superati(actor))))
        except LookupError:
            return self._json(404, {"error": "ricordo inesistente"})
        except ValueError as e:
            return self._json(400, {"error": str(e)})
        except Exception as e:
            sys.stderr.write("[euri-mem] ricordi errore: %s\n" % type(e).__name__)
            return self._json(500, {"error": "non riuscito"})

    def _scambio(self):
        try:
            d = self._read_json(); actor = str(d.get("actor") or "").strip(); turni = d.get("turni")
            if not actor or not isinstance(turni, list) or not turni or not all(
                    isinstance(t, dict) and t.get("role") in _VALID_ROLES and t.get("turn_ref")
                    and str(t.get("text") or "").strip() for t in turni):
                return self._json(400, {"error": "scambio non valido"})
            return self._json(200, {"ok": True, "ref": _append_scambio(actor, str(d.get("session_id") or ""), turni)})
        except (ValueError, TypeError):
            return self._json(400, {"error": "scambio non valido"})
        except Exception as e:
            sys.stderr.write("[euri-mem] scambio errore: %s\n" % type(e).__name__)
            return self._json(500, {"error": "non riuscito"})

    def do_POST(self):
        p = urlparse(self.path)
        if p.path == "/ricordi" and M3_ON:
            return self._ricordi()
        if p.path == "/scambio":
            return self._scambio()
        if p.path != "/turn":
            return self._json(404, {"error": "not found"})
        try:
            d = self._read_json()
        except ValueError:
            return self._json(400, {"error": "json non valido"})
        actor = (str(d.get("actor", "")) or "").strip()
        role = (str(d.get("role", "")) or "").strip()
        text = str(d.get("text", ""))
        session_id = (str(d.get("session_id", "")) or "").strip()
        turn_ref = (str(d.get("turn_ref", "")) or "").strip()
        if not actor:
            return self._json(400, {"error": "actor obbligatorio (identità lato server)"})
        if role not in _VALID_ROLES:
            return self._json(400, {"error": "role deve essere user|assistant"})
        if not turn_ref:
            return self._json(400, {"error": "turn_ref obbligatorio (idempotenza)"})
        if not text.strip():
            return self._json(400, {"error": "testo vuoto"})
        try:
            ref = _append_turn(actor, session_id, role, text, turn_ref)
            return self._json(200, {"ok": True, "ref": ref})
        except Exception as e:
            sys.stderr.write("[euri-mem] turn errore: %s\n" % e)
            return self._json(500, {"error": str(e)})


def main():
    global STORE, SERIES, CATALOG, RICORDI
    STORE = SQLiteMemoryStore.open(DATI, SCOPE, create=False)
    if M3_ON:
        RICORDI = Ricordi(STORE, SCOPE, famiglia=FAMIGLIA, chiedi=cliente(M3_LLM))
    SERIES = SeriesStore(STORE)
    try:
        CATALOG = load_catalog(SENSORS)
    except Exception as e:                      # senza catalogo /serie risponde non riconosciuto
        sys.stderr.write("[euri-mem] catalogo non caricato (%s): /serie disattivato\n" % e)
        CATALOG = None
    sys.stderr.write("[euri-mem] memoria+serie su http://%s:%d  (dati: %s, scope: %s)\n"
                     % (HOST, PORT, DATI, SCOPE.value))
    sys.stderr.flush()
    HTTPServer((HOST, PORT), H).serve_forever()           # single-thread: sqlite su un thread


if __name__ == "__main__":
    main()
