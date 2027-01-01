"""La casa: stanze, persone, sinonimi e indirizzi. Stanno in un file, non nel codice.

Il file vero e' ``config/casa.json`` (non va in git); ``config/casa.esempio.json`` descrive una casa
inventata e serve per le prove e come modello. ``EURI_CASA`` indica un altro file: se e' impostata e
il file manca ci si ferma, perche' lavorare in silenzio sulla casa d'esempio darebbe risposte false.

Solo libreria standard: lo leggono anche i servizi che girano con il Python di sistema.
Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import json
import os
import pathlib

CONFIG = pathlib.Path(__file__).resolve().parents[1] / "config"


#: impianti che una casa puo' non avere. Dichiararli assenti e' diverso da un sensore che non risponde:
#: un impianto che non c'e' non si nomina, una misura che manca si'.
IMPIANTI = frozenset({"fotovoltaico", "gas", "clima"})


def percorso() -> pathlib.Path:
    scelto = os.environ.get("EURI_CASA")
    if scelto:
        return pathlib.Path(scelto)
    vero = CONFIG / "casa.json"
    return vero if vero.exists() else CONFIG / "casa.esempio.json"


def sensori() -> pathlib.Path:
    vero = CONFIG / "sensors.yaml"
    return vero if vero.exists() else CONFIG / "sensors.esempio.yaml"


def valida(casa: dict) -> dict:
    """Un nome di stanza sbagliato deve fermare l'avvio, non sparire da una risposta."""
    zone = casa["zone"]
    for z, d in zone.items():
        if d["temp"][0] not in ("sensor", "climate_attr") or len(d["temp"]) != 2:
            raise ValueError(f"casa: zona {z}: 'temp' non valido")
    usate = [("alias " + a, ch) for a, ch in casa["alias"].items()]
    usate += [(k, casa[k]) for k in ("zone_predefinite", "zone_notte", "zone_racconto_notte")]
    for dove, chiavi in usate:
        ignote = [c for c in chiavi if c not in zone]
        if ignote:
            raise ValueError(f"casa: {dove}: zone sconosciute {ignote}")
    assenti = casa.get("impianti_assenti") or []
    ignoti = [x for x in assenti if x not in IMPIANTI]
    if ignoti:
        raise ValueError(f"casa: impianti_assenti: {ignoti} non riconosciuti, si puo' scrivere {sorted(IMPIANTI)}")
    if "fotovoltaico" in assenti and ((casa.get("home_assistant") or {}).get("energia") or {}).get("fotovoltaico"):
        raise ValueError("casa: il fotovoltaico e' fra gli impianti assenti ma ha un sensore in home_assistant.energia")
    return casa


def carica(file=None) -> dict:
    with open(file or percorso(), encoding="utf-8") as f:
        return valida(json.load(f))


CASA = carica()
ASSENTI = frozenset(CASA.get("impianti_assenti") or ())
