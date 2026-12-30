"""Tabella comune dei periodi: da un significato ("SETTIMANA_SCORSA") all'intervallo. Nessuna lingua, nessun dominio.

Tre livelli separati: una lingua trasforma le parole in un ``Periodo`` (``lang_it/periodi.py``); questa tabella dice che cosa
quel significato vale, uguale per tutti i componenti; il motore (``temporale.py``) fa i conti. La tabella scrive sempre il
``modo``: non si appoggia al predefinito della libreria, che cosi' puo' cambiare senza cambiare il senso delle parole.
Solo libreria standard, Python 3.8+. Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, NamedTuple, Optional, Tuple

from . import temporale as t


class Periodo(NamedTuple):
    chiave: str
    n: int = 1
    da: Optional[str] = None       # date ISO, solo per DATE, DA_DATA e MESE
    a: Optional[str] = None


class Irrisolto(NamedTuple):
    """Un periodo e' stato chiesto, ma non si puo' usare. Non e' "nessun periodo": chi lo riceve non deve ripiegare su un altro.
    INESISTENTE, ROVESCIATO, NON_CAPITO, PIU_PERIODI vengono dalla lingua; OLTRE_LIMITE, NON_SUPPORTATO da chi deve rispondere."""
    motivo: str
    limite: int = 0


#: significato -> (unita', quante per ogni n, modo, unita' da saltare)
TABELLA = {
    "OGGI": ("GIORNO", 1, "CORRENTE", 0),
    "IERI": ("GIORNO", 1, "COMPLETI", 0),
    "ALTRO_IERI": ("GIORNO", 1, "COMPLETI", 1),
    "IERI_E_OGGI": ("GIORNO", 1, "COMPLETI_E_CORRENTE", 0),
    "ULTIMI_GIORNI": ("GIORNO", 1, "COMPLETI_E_CORRENTE", 0),
    "ULTIME_SETTIMANE": ("GIORNO", 7, "COMPLETI_E_CORRENTE", 0),
    "ULTIMI_MESI": ("GIORNO", 30, "COMPLETI_E_CORRENTE", 0),     # come finora nei consumi: 30 giorni, non mesi di calendario
    "RECENTE": ("GIORNO", 7, "COMPLETI_E_CORRENTE", 0),          # "ultimamente", e quando nessun periodo e' detto
    "GIORNI_COMPLETI": ("GIORNO", 1, "COMPLETI", 0),             # detto esplicitamente: senza la giornata in corso
    "SETTIMANE_COMPLETE": ("SETTIMANA", 1, "COMPLETI", 0),
    "MESI_COMPLETI": ("MESE", 1, "COMPLETI", 0),
    "ULTIME_ORE": ("ORA", 1, "MOBILE", 0),
    "QUESTA_SETTIMANA": ("SETTIMANA", 1, "CORRENTE", 0),
    "SETTIMANA_SCORSA": ("SETTIMANA", 1, "COMPLETI", 0),
    "QUESTO_MESE": ("MESE", 1, "CORRENTE", 0),
    "MESE_SCORSO": ("MESE", 1, "COMPLETI", 0),
    "QUESTO_ANNO": ("ANNO", 1, "CORRENTE", 0),
    "ANNO_SCORSO": ("ANNO", 1, "COMPLETI", 0),
}  # type: Dict[str, Tuple[str, int, str, int]]


def risolvi(c: t.Contesto, p: Periodo) -> Dict[str, Any]:
    """L'intervallo [inizio, fine) in microsecondi. ``corrente_da``: da dove comincia la giornata in corso, se e' compresa: cio'
    che viene prima e' fatto di giorni interi. FUTURO: comincia dopo l'istante di riferimento."""
    if p.chiave in TABELLA:
        unita, volte, modo, salta = TABELLA[p.chiave]
        r = t.esegui(c, {"op": "INTERVALLO", "unita": unita, "quanti": p.n * volte, "modo": modo, "salta": salta})
        if r["stato"] == "OK" and modo == "CORRENTE":
            r["corrente_da"] = t.esegui(c, {"op": "INTERVALLO", "unita": "GIORNO", "quanti": 1, "modo": "CORRENTE"})["inizio"]
        return r
    if p.chiave not in ("DATE", "DA_DATA", "MESE") or p.da is None or (p.chiave == "DATE") != (p.a is not None):
        return {"stato": "NON_VALIDA", "motivo": "periodo sconosciuto"}
    a = p.a if p.a is not None else p.da
    if p.chiave == "MESE":
        try:
            g = date(*(int(x) for x in p.da.split("-"))).replace(day=1)
            a = ((g + timedelta(32)).replace(day=1) - timedelta(1)).isoformat()
        except (ValueError, TypeError, OverflowError):
            return {"stato": "NON_VALIDA", "motivo": "mese non valido"}
    r = t.esegui(c, {"op": "INTERVALLO_DATE", "da": p.da, "a": a})
    if r["stato"] != "OK":
        return r
    if r["inizio"] > c.adesso:
        return dict(r, stato="FUTURO")
    r.setdefault("corrente_da", None)
    if p.chiave == "DA_DATA" or r["fine"] > c.adesso:      # quello che deve ancora venire non c'e'
        oggi = t.esegui(c, {"op": "INTERVALLO", "unita": "GIORNO", "quanti": 1, "modo": "CORRENTE"})
        r.update(fine=c.adesso, corrente_da=oggi["inizio"])
    return r


def giorni(c: t.Contesto, r: Dict[str, Any]) -> Tuple[date, date, bool]:
    """(primo giorno, ultimo giorno intero, c'e' anche la giornata in corso). Senza giorni interi l'ultimo precede il primo."""
    fine = r["corrente_da"] if r["corrente_da"] is not None else r["fine"]
    return t.data_locale(r["inizio"], c.zona), t.data_locale(fine - 1, c.zona), r["corrente_da"] is not None


def fascia(c: t.Contesto, da: date, da_ora: str, a: date, a_ora: str) -> Tuple[int, int]:
    """Fra due ore locali, anche a cavallo della mezzanotte e del cambio d'ora: l'ora doppia vale la prima volta, quella saltata si sposta avanti.
    Se lo spostamento porta l'inizio dopo la fine, rifiuta."""
    q = {"op": "ISTANTE", "doppia": "PRIMA", "saltata": "AVANTI"}
    x, y = (t.esegui(c, dict(q, data=g.isoformat(), ora=o)) for g, o in ((da, da_ora), (a, a_ora)))
    if x["stato"] != "OK" or y["stato"] != "OK":
        raise ValueError("fascia non valida")
    if y["istante"] < x["istante"]:
        raise ValueError("fascia rovesciata")
    return x["istante"], y["istante"]
