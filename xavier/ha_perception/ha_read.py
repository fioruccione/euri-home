#!/usr/bin/env python3
"""Percezione della casa in SOLA LETTURA via Home Assistant REST API.

Principi:
- SOLO letture: questo modulo definisce esclusivamente richieste GET. Non esiste alcun metodo
  che chiami servizi o scriva stati. HA continua a funzionare in autonomia; il controllo manuale
  degli abitanti resta sovrano.
- Il token long-lived vive SOLO nel backend: letto dal file 600 e usato unicamente nell'header
  Authorization. Non viene mai stampato, loggato, inserito nei prompt o restituito.
"""
import os, re, json, urllib.request, urllib.error

import unita


def _casa():
    """La casa (stanze, indirizzi, sensori) sta in un file: EURI_CASA, oppure config/ del repository."""
    qui = os.path.dirname(os.path.abspath(__file__))
    p = os.environ.get("EURI_CASA")
    if not p:
        c = os.path.join(qui, "..", "..", "config")
        p = next((x for x in (os.path.join(c, "casa.json"), os.path.join(c, "casa.esempio.json")) if os.path.exists(x)), None)
        if not p:
            raise SystemExit("manca il file della casa: imposta EURI_CASA")
    with open(p, encoding="utf-8") as f:
        return json.load(f)


_TUTTO = _casa()
CASA = _TUTTO["home_assistant"]
ASSENTI = frozenset(_TUTTO.get("impianti_assenti") or ())       # impianti che in questa casa non ci sono
_PIANO = CASA.get("piano_senza_termostato") or {}

HA_URL = (os.environ.get("HA_URL") or CASA["url"]).rstrip("/")
TOKEN_FILE = os.environ.get("HA_TOKEN_FILE", os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".strumenti", "ha_token"))
TIMEOUT = float(os.environ.get("HA_TIMEOUT", "6"))

# Entita' grezze da ESCLUDERE dallo snapshot: la loro lettura in HA e' scalata in modo errato
# (es. climate.thermostat Tuya del primo piano -> attuale 37.0/target 3.8, non fisici; la
# correzione sul pannello e' fatta via template e non arriva a /api/states). Il primo piano
# viene percepito dai segnali AFFIDABILI qui sotto, non da quell'entita'. Override via env.
EXCLUDE_IDS = set(x.strip() for x in os.environ.get(
    "HA_EXCLUDE_IDS", ",".join(CASA["escludi"])).split(",") if x.strip())
FP_SETPOINT = os.environ.get("HA_FP_SETPOINT", _PIANO.get("setpoint"))   # target reale 1o piano
FP_HEATING  = os.environ.get("HA_FP_HEATING", _PIANO.get("riscaldamento"))  # on/off 1o piano

# Consumo elettrico: ignora le potenze sotto soglia (standby). Dispositivi/rele' accesi: salta i
# toggle di configurazione (non sono "periferiche accese"). Entrambi configurabili via env.
POWER_MIN_W = float(os.environ.get("HA_POWER_MIN_W", "5"))      # W minimi per essere riportati
# Sensori di potenza da saltare: i "grezza (x10)" sono valori non scalati (reale = /10); esiste il
# gemello "reale". Toggle di configurazione (non periferiche): luce di stato, infrarossi camera, ecc.
POW_SKIP = [s.strip().lower() for s in os.environ.get(
    "HA_POWER_SKIP", "grezza,(x10),x10").split(",") if s.strip()]
SW_SKIP = [s.strip().lower() for s in os.environ.get(
    "HA_SWITCH_SKIP", "luce di stato,segui il movimento,blocco bambini,child lock,luce infrarossa, audio").split(",") if s.strip()]

class HAError(RuntimeError): pass

# Energia elettrica: si riconosce l'entita' esatta, mai il nome. Due Shelly si chiamano entrambi
# "Channel 1 Potenza" (uno sul fotovoltaico, uno sul contatore) ed Euri li scambiava.
_E = CASA["energia"]
E_FV = _E.get("fotovoltaico")
E_RETE = _E.get("rete")                                           # + prelievo, - immissione
E_LINEE = [tuple(x) for x in _E.get("linee", ())]                     # (nome, entita')
# Canali senza pinza collegata (lo zero non e' una misura) e doppioni.
E_IGNORA = set(_E.get("ignora", ()))
E_PORTATILI = tuple(tuple(x) for x in _E.get("portatili", ()))
_VOCI_PORTATILE = (("photovoltaics_input", "ingresso dal suo pannellino"), ("grid_input", "ricarica dalla rete"),
                   ("direct_current_out", "uscita 12 V"), ("alternating_current_out", "uscita 230 V"))


def _watt(e):
    a = (e or {}).get("attributes", {}) or {}
    try:
        v = float(e.get("state"))
    except (TypeError, ValueError, AttributeError):
        return None
    if v != v or v in (float("inf"), float("-inf")):
        return None
    return unita.watt(v, a.get("unit_of_measurement"))


def _manca(e):
    """Perche' non c'e' il numero: un sensore collegato per sbaglio si dice, non si confonde con uno spento."""
    u = ((e or {}).get("attributes") or {}).get("unit_of_measurement")
    return "non disponibile" if not u or unita.watt(1.0, u) is not None else "sensore sbagliato nella configurazione, misura %s e non una potenza" % u


def blocco_energia(by_id):
    """Righe dell'energia con nomi che dicono cosa misurano. Il totale lo calcola il codice."""
    fv, rete = (_watt(by_id.get(i)) for i in (E_FV, E_RETE))
    linee = [(n, _watt(by_id.get(i))) for n, i in E_LINEE]
    r = []
    senza_fv = "fotovoltaico" in ASSENTI
    if not senza_fv:
        r.append("- Produzione dei pannelli fotovoltaici di casa: " + ("%.0f W" % max(0.0, fv) if fv is not None else _manca(by_id.get(E_FV))))
    if rete is None:
        r.append("- Rete elettrica: " + _manca(by_id.get(E_RETE)))
    elif senza_fv and rete < -50:            # senza pannelli non si immette niente: il segno e' sbagliato, e con lui il totale
        r.append("- Rete elettrica: misura non utilizzabile, segna energia immessa ma in casa non ci sono pannelli (verso del sensore da controllare)")
    elif senza_fv:
        r.append("- Consumo totale della casa adesso, tutto prelevato dalla rete: %.0f W" % max(0.0, rete))
    elif abs(rete) < 50:
        r.append("- Rete elettrica: scambio quasi nullo (%.0f W)" % abs(rete))
    else:
        r.append("- Rete elettrica: %s %.0f W" % ("si PRELEVANO" if rete > 0 else "si IMMETTONO", abs(rete)))
    if fv is not None and rete is not None and not senza_fv:
        r.append("- Consumo totale della casa adesso (pannelli + rete): %.0f W" % max(0.0, fv + rete))
    parti = ["%s %.0f W" % (n, v) for n, v in linee if v is not None]
    if parti:
        r.append("- Come si divide il consumo totale: " + ", ".join(parti))
    appar, port, altro = [], {}, {E_FV, E_RETE} | {i for _, i in E_LINEE} | E_IGNORA
    for eid, e in by_id.items():
        a = e.get("attributes", {}) or {}; nome = " ".join((a.get("friendly_name") or eid).split())
        if not eid.startswith("sensor.") or a.get("device_class") != "power" or eid in altro \
                or any(p in nome.lower() for p in POW_SKIP):
            continue
        w = _watt(e)
        if w is None or abs(w) < POWER_MIN_W:
            continue
        for chiave, etichetta in E_PORTATILI:
            if chiave in eid:
                voce = next((v for k, v in _VOCI_PORTATILE if k in eid), None)
                if voce: port.setdefault(etichetta, []).append("%s %.0f W" % (voce, w))
                break
        else:
            appar.append((w, "%s %.0f W" % (nome.replace(" Potenza", "").replace(" Power", ""), w)))
    if appar:
        r.append("- Singoli apparecchi misurati (gia' compresi nel totale, non sommarli): "
                 + ", ".join(t for _, t in sorted(appar, key=lambda x: -x[0])[:10]))
    for k, v in port.items():
        r.append("- %s, separata dall'impianto di casa: %s" % (k[0].upper() + k[1:], ", ".join(v)))
    return "Energia elettrica (potenze di adesso):\n" + "\n".join(r)

def _token():
    """Legge il token dal file 600. Valore mai restituito al chiamante né stampato."""
    try:
        with open(TOKEN_FILE) as f:
            t = f.read().strip()
    except FileNotFoundError:
        raise HAError("token HA assente: crea il file 600 %s" % TOKEN_FILE)
    if not t:
        raise HAError("token HA vuoto in %s" % TOKEN_FILE)
    return t

def _get(path):
    """UNICA primitiva di rete del modulo: una GET autenticata. Nessuna scrittura possibile."""
    req = urllib.request.Request(HA_URL + path, method="GET")
    req.add_header("Authorization", "Bearer " + _token())   # token solo qui, mai altrove
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.status, json.loads(r.read().decode() or "null")
    except urllib.error.HTTPError as e:
        return e.code, None

# --- letture tipizzate -------------------------------------------------------
def api_running():   return _get("/api/")                 # {"message":"API running."}
def get_config():    return _get("/api/config")           # versione, unità, location_name...
def get_states():    return _get("/api/states")           # lista di tutti gli stati
def admin_probe():   return _get("/api/error_log")[0]     # 200 se account admin, 401/403 altrimenti

def verify_permissions():
    """Verifica i permessi EFFETTIVI dell'account (solo GET). Nessun dato sensibile nel ritorno
    oltre a conteggi/versione; nessun token."""
    out = {"ha_url": HA_URL}
    st_api, api = api_running()
    out["api"] = st_api
    out["auth_ok"] = (st_api == 200)
    st_cfg, cfg = get_config()
    out["config"] = st_cfg
    if isinstance(cfg, dict):
        out["version"] = cfg.get("version"); out["location"] = cfg.get("location_name")
        out["unit_temp"] = (cfg.get("unit_system") or {}).get("temperature")
    st_states, states = get_states()
    out["states"] = st_states
    if isinstance(states, list):
        out["entity_count"] = len(states)
        doms = {}
        for e in states:
            d = e.get("entity_id", ".").split(".", 1)[0]
            doms[d] = doms.get(d, 0) + 1
        out["domains"] = dict(sorted(doms.items(), key=lambda kv: -kv[1]))
    out["account_admin"] = (admin_probe() == 200)
    out["mode"] = "READ-ONLY (il modulo non espone alcuna scrittura)"
    return out

CURATED = ("climate", "sensor", "binary_sensor", "light", "switch", "cover", "lock", "weather")

def snapshot(domains=CURATED, max_per_domain=40):
    """STATO CASA compatto per il contesto. Solo letture; valori destinati al backend."""
    st, states = get_states()
    if st != 200 or not isinstance(states, list):
        raise HAError("lettura stati fallita (HTTP %s)" % st)
    want = set(domains)
    lines = []
    for e in states:
        eid = e.get("entity_id", "")
        dom = eid.split(".", 1)[0]
        if dom not in want:
            continue
        attrs = e.get("attributes", {}) or {}
        name = attrs.get("friendly_name", eid)
        val = e.get("state")
        unit = attrs.get("unit_of_measurement", "")
        extra = ""
        if dom == "climate":
            extra = " (target=%s, attuale=%s)" % (attrs.get("temperature"), attrs.get("current_temperature"))
        lines.append("%s: %s%s%s" % (name, val, (" " + unit) if unit else "", extra))
    return "\n".join(lines[:max_per_domain * len(want)])

LEGENDA = (
    "Legenda (leggila prima di giudicare): ogni valore riporta la sua UNITA' di misura. "
    "Per il clima 'modalita'' e' lo stato impostato (off/heat/cool/heat_cool/auto) e 'azione' e' "
    "cio' che il dispositivo sta facendo ORA (heating/cooling/idle/off): un target basso con "
    "modalita'=off NON e' un'anomalia. Le entita' 'non disponibili' sono elencate a parte e NON "
    "vanno interpretate come guasti o anomalie. Gli 'interruttori/rele' accesi' sono stati "
    "ELETTRICI (ON) e NON indicano che porte, finestre o il garage siano aperti: apertura/chiusura "
    "si leggono solo dalle sezioni aperture/serrature. Riferisci solo cio' che risulta dai dati; "
    "se un dato manca, dillo invece di ipotizzare."
)

_COORDINATE = re.compile(r"\(-?\d+\.\d+, ?-?\d+\.\d+\)")

def _u(val, unit):
    return "%s%s" % (val, (" " + unit) if unit else "")

def leggi_stati():
    st, states = get_states()
    if st != 200 or not isinstance(states, list):
        raise HAError("lettura stati fallita (HTTP %s)" % st)
    return states

def snapshot_casa(states=None):
    """STATO CASA per il contesto conversazione, con SIGNIFICATO degli attributi, UNITA' di misura
    e MODALITA' operativa dei dispositivi, cosi' Euri distingue anomalie effettive da ipotesi.
    Solo letture."""
    st_cfg, cfg = get_config()
    sys_unit = ((cfg or {}).get("unit_system") or {}).get("temperature", "°C") if isinstance(cfg, dict) else "°C"
    states = leggi_stati() if states is None else states
    clim = []; temp = []; hum = []; luci = []; aperti = []; moto = []; serr = []; cov = []; meteo = []; pers = []; indisp = []
    acc_sw = []
    by_id = {e.get("entity_id", ""): e for e in states}
    for e in states:
        eid = e.get("entity_id", ""); dom = eid.split(".", 1)[0]
        if eid in EXCLUDE_IDS:          # entita' con lettura scalata male: non riportarla affatto
            continue
        a = e.get("attributes", {}) or {}; name = a.get("friendly_name", eid); val = e.get("state")
        dc = a.get("device_class"); unit = a.get("unit_of_measurement", "")
        rilevante = dom in ("climate", "lock", "cover", "weather", "person") or \
            (dom == "sensor" and dc in ("temperature", "humidity")) or \
            (dom == "binary_sensor" and dc in ("door", "window", "opening", "garage_door"))
        if dom == "climate" and val == "unknown" and a.get("current_temperature") is not None:
            # la valvola non comunica la modalita', ma temperatura e impostazione si leggono: non e' "non disponibile"
            tu = a.get("temperature_unit") or sys_unit
            clim.append("%s: modalita' non comunicata, target=%s" % (name, _u(a["temperature"], tu) if a.get("temperature") is not None else "non comunicato"))
            continue
        if val in ("unavailable", "unknown", None, ""):
            if rilevante:
                indisp.append(name)
            continue
        if dom == "climate":
            mode = val                                   # modalita' impostata
            action = a.get("hvac_action")                # azione in corso
            cur = a.get("current_temperature"); tgt = a.get("temperature")
            tu = a.get("temperature_unit") or sys_unit
            parts = ["modalita'=%s" % mode]
            if action: parts.append("azione=%s" % action)
            if cur is not None: parts.append("attuale=%s" % _u(cur, tu))
            if tgt is not None: parts.append("target=%s" % _u(tgt, tu))
            clim.append("%s: %s" % (name, ", ".join(parts)))
        elif dom == "sensor" and dc == "temperature":
            temp.append("%s=%s" % (name, _u(val, unit or sys_unit)))
        elif dom == "sensor" and dc == "humidity":
            hum.append("%s=%s" % (name, _u(val, unit or "%")))
        elif dom == "switch" and val == "on":
            if not any(p in (name or "").lower() for p in SW_SKIP):
                acc_sw.append(name)
        elif dom == "light" and val == "on":
            luci.append(name)
        elif dom == "binary_sensor" and dc in ("door", "window", "opening", "garage_door"):
            aperti.append("%s=%s" % (name, "aperto" if val == "on" else "chiuso"))
        elif dom == "binary_sensor" and val == "on" and dc in ("motion", "occupancy", "presence"):
            moto.append(name)
        elif dom == "lock":
            serr.append("%s=%s" % (name, {"locked": "bloccato", "unlocked": "sbloccato"}.get(val, val)))
        elif dom == "cover" and val != "closed":
            cov.append("%s=%s" % (name, val))
        elif dom == "weather" and _COORDINATE.search(name):
            continue                                     # stazioni doppie col nome fatto di coordinate
        elif dom == "weather":
            meteo.append("%s: %s, %s" % (name, val, _u(a.get("temperature"), a.get("temperature_unit") or sys_unit)))
        elif dom == "person":
            pers.append("%s=%s" % (name, {"home": "a casa", "not_home": "fuori"}.get(val, val)))
    # Primo piano: percezione dai segnali AFFIDABILI (climate.thermostat escluso: scala errata)
    sp = by_id.get(FP_SETPOINT); hz = by_id.get(FP_HEATING)
    fp = []
    if hz is not None and hz.get("state") not in ("unavailable", "unknown", None, ""):
        fp.append("riscaldamento=%s" % ("attivo" if hz.get("state") == "on" else "spento"))
    if sp is not None and sp.get("state") not in ("unavailable", "unknown", None, ""):
        spu = (sp.get("attributes", {}) or {}).get("unit_of_measurement") or sys_unit
        fp.append("target(setpoint)=%s" % _u(sp.get("state"), spu))
    if fp:
        clim.insert(0, _PIANO["nome"] + ": " + ", ".join(fp)
                    + "; le temperature vengono dalle valvole, vicino ai termosifoni")
    b = [LEGENDA, ""]
    aperti_aperti = [x for x in aperti if x.endswith("aperto")]
    if clim: b.append("Clima: " + "; ".join(clim))
    if temp: b.append("Temperature: " + "; ".join(temp))
    if hum: b.append("Umidita': " + "; ".join(hum))
    if luci: b.append("Luci accese: " + ", ".join(luci))
    if acc_sw: b.append("Dispositivi/rele' accesi: " + ", ".join(acc_sw[:20]))
    b.append(blocco_energia(by_id))
    if aperti_aperti: b.append("Aperture APERTE: " + ", ".join(x.split("=")[0] for x in aperti_aperti))
    if moto: b.append("Movimento rilevato: " + ", ".join(moto))
    if serr: b.append("Serrature: " + "; ".join(serr))
    if cov: b.append("Tapparelle/cover non chiuse: " + "; ".join(cov))
    if meteo: b.append("Meteo: " + "; ".join(meteo))
    if pers: b.append("Persone: " + "; ".join(pers))
    if indisp: b.append("Non disponibili (NON e' un'anomalia): " + ", ".join(indisp))
    return "\n".join(b)

if __name__ == "__main__":
    try:
        info = verify_permissions()
    except HAError as e:
        print("NON pronto:", e); raise SystemExit(1)
    print("=== permessi effettivi dell'account HA (solo letture) ===")
    for k in ("ha_url", "auth_ok", "api", "config", "states", "account_admin", "version", "location", "unit_temp", "entity_count", "mode"):
        if k in info: print("  %-16s %s" % (k, info[k]))
    print("  domini:", info.get("domains"))
    print("\n=== esempio STATO CASA (set curato) ===")
    try:
        snap = snapshot()
        print("\n".join(snap.splitlines()[:15]) or "(nessuna entità nei domini curati)")
    except HAError as e:
        print(" ", e)
