"""Fatti dell'impianto come dati, con identificativi che non dipendono da nessuna lingua. Ogni numero dice di quale grandezza e', con quale unita'
e in quale ruolo: "ogni 3 min" e "per 3 h" non si possono scambiare, e un numero di tentativi non puo' avere un'unita' di tempo.
Per ora accompagnano la frase scritta a mano e si controllano con lei; al modello arriva ancora solo la frase.

Un fatto: {"id", "subject", "predicate", "object" (nome o lista), "negated", "when": [condizioni], altri ruoli}.
Una quantita': {"quantity", "value", "unit"}; una condizione aggiunge "op" e, se serve, "for" (per quanto tempo deve valere)."""
import re

UNITA = {"W": "power", "s": "time", "min": "time", "h": "time", "degC": "temperature", "m3/h": "gas_flow", "clock": "clock", "count": "count"}
GRANDEZZE = {"grid_import": "power", "house_consumption": "power", "pv_production": "power", "appliance_power": "power", "duration": "time", "interval": "time",
             "delay": "time", "valve_temperature": "temperature", "temperature_gap": "temperature", "setpoint": "temperature", "threshold": "temperature",
             "gas_rate": "gas_flow", "time_of_day": "clock", "attempts": "count"}
OPERATORI = ("<", ">", "=", "~", "between")


def quantita(x):
    """Tutte le quantita' dentro un fatto, a qualunque profondita'."""
    if isinstance(x, dict):
        return ([x] if "quantity" in x else []) + [q for v in x.values() for q in quantita(v)]
    return [q for v in x for q in quantita(v)] if isinstance(x, list) else []


def _valori(q):
    return [(v, q["unit"]) for v in (q["value"] if isinstance(q["value"], list) else [q["value"]])]


_NUM = r"(\d+(?:,\d+)?|un|una)"
_NEL_TESTO = [(re.compile(r"\b" + _NUM + r" " + u), k) for u, k in (
    (r"W\b", "W"), (r"second[oi]\b", "s"), (r"minut[oi]\b", "min"), (r"or[ae]\b", "h"), (r"°C", "degC"), (r"m³ all'ora", "m3/h"), (r"(?:sola )?volta\b", "count"))]
_ORARIO = re.compile(r"\b(?:alle|dalle|le) (\d{1,2})(?::(\d\d))?\b")
_DA_A = re.compile(r"\bda (\d+) a (\d+) °C")


def numeri(testo):
    """{(valore, unita')} scritti nella frase. Orari in minuti dalla mezzanotte."""
    r = {(1.0 if m.group(1) in ("un", "una") else float(m.group(1).replace(",", ".")), u) for x, u in _NEL_TESTO for m in x.finditer(testo)}
    r |= {(float(v), "degC") for m in _DA_A.finditer(testo) for v in m.groups()}
    return r | {(float(int(m.group(1)) * 60 + int(m.group(2) or 0)), "clock") for m in _ORARIO.finditer(testo)}


def controlla(fatti, testo):
    """Errori in chiaro: ruoli e unita' che non vanno d'accordo, e numeri che stanno nella frase e non nei fatti, o il contrario."""
    e, visti = [], set()
    for f in fatti:
        k = f.get("id", "?")
        if k in visti or not all(f.get(c) for c in ("id", "subject", "predicate")): e.append("fatto %s doppio o incompleto" % k)
        visti.add(k)
        for q in quantita(f):
            g, u = GRANDEZZE.get(q["quantity"]), UNITA.get(q.get("unit"))
            if not g or g != u: e.append("%s: %s non si misura in %s" % (k, q["quantity"], q.get("unit")))
            if q.get("op", "=") not in OPERATORI: e.append("%s: operatore %r" % (k, q["op"]))
    a, b = {(float(v), u) for f in fatti for q in quantita(f) for v, u in _valori(q)}, numeri(testo)
    return e + ["%s %s %s" % (v, u, "solo nei fatti" if (v, u) in a else "solo nella frase") for v, u in sorted(a ^ b)]
