"""Dove si ferma un dato: quattro domande separate, perche' "non lo ricevo" non vuol dire "non esiste".
  dispositivo  l'apparecchio lo misura o lo conosce?    SI | NO | NON_VERIFICATO
  ha           Home Assistant ha un'entita' che lo da'?  SI | NO | NON_VERIFICATO
  euri         quell'entita' viene passata a Euri?       true | false
  adesso       in questo momento si legge?               calcolato qui dagli stati, mai scritto a mano
Una voce: {"che", "dispositivo", "ha", "euri", "entita" (se euri), "prove": {"dispositivo": origine, "ha": origine}, "verificato", "nota"}.
Qui si decide soltanto un codice; le parole stanno in schede_it.py. Nessuna rete."""
from datetime import date

RISPOSTE = ("SI", "NO", "NON_VERIFICATO")
ASSENTE = ("unavailable", "unknown", None, "")


def da_nome(che):
    """Una voce vecchia, solo testo: nessuno ha verificato niente, quindi non si afferma niente."""
    return {"che": che, "dispositivo": "NON_VERIFICATO", "ha": "NON_VERIFICATO", "euri": False}


def codice(v, stati):
    if v["euri"]:
        return "LEGGIBILE" if (stati.get(v["entita"]) or {}).get("state") not in ASSENTE else "ORA_NON_LEGGIBILE"
    if v["ha"] == "SI":
        return "NON_PASSATO"
    if v["dispositivo"] == "NO":
        return "NON_MISURATO"                 # l'unico caso in cui si puo' dire che non esiste, e serve una prova
    if v["ha"] == "NO":
        return "NON_IN_HA" if v["dispositivo"] == "SI" else "NON_IN_HA_DISPOSITIVO_IGNOTO"
    return "NON_VERIFICATO"


def controlla(v):
    e, prove = [], v.get("prove") or {}
    for c in ("dispositivo", "ha"):
        if v.get(c) not in RISPOSTE: e.append("%s: %s %r" % (v.get("che"), c, v.get(c)))
        elif v[c] != "NON_VERIFICATO" and not prove.get(c): e.append("%s: %s=%s senza prova" % (v.get("che"), c, v[c]))
    if not v.get("che") or not isinstance(v.get("euri"), bool): e.append("%s: incompleta" % v.get("che"))
    if v.get("euri") and (v.get("ha") != "SI" or not v.get("entita")): e.append("%s: arriva a Euri ma non risulta in Home Assistant" % v.get("che"))
    if v.get("dispositivo") == "NO" and v.get("ha") == "SI": e.append("%s: nessuno lo misura ma Home Assistant ce l'ha" % v.get("che"))
    if prove:
        try: date.fromisoformat(v.get("verificato", ""))
        except (TypeError, ValueError): e.append("%s: data %r" % (v.get("che"), v.get("verificato")))
    return e
