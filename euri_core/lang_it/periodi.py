"""Dall'italiano al significato di un periodo ("la settimana scorsa" -> SETTIMANA_SCORSA). Qui non si calcolano intervalli: lo fa
``euri_core.periodi`` con la tabella comune.

Un solo lettore per tutti i componenti. Le date senza anno sono le piu' recenti non future; di un intervallo lo e' l'inizio, e la fine
lo segue. Un periodo detto ma impossibile, ambiguo o non capito e' ``Irrisolto``: non diventa mai un altro periodo. Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import datetime as _dt
import re

from ..periodi import Irrisolto, Periodo

GIORNI = ("lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica")
MESI = ("gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto",
        "settembre", "ottobre", "novembre", "dicembre")
NUMERI = {"due": 2, "tre": 3, "quattro": 4, "cinque": 5, "sei": 6, "sette": 7, "otto": 8, "nove": 9,
          "dieci": 10, "quindici": 15, "venti": 20, "trenta": 30}

_M = "(" + "|".join(MESI) + ")"
_G = r"(\d{1,2}|primo)"
#: un anno detto accanto al mese: "2025", "dell'anno scorso", "scorso"
_A = r"(?:\s+(\d{4}\b|(?:dell['’]\s?)?anno (?:scorso|passato)|scorso\b))?"
_N_GIORNI = re.compile(r"ultim[ei]\s+(\w+)\s+(giorn|settiman|mes)\w*(\s+(?:complet|inter)[aeio])?")
_ORE = re.compile(r"ultim[ei]\s+(\w+)\s+or[ae]\b")
_DATA = re.compile(r"\b" + _G + r"\s+" + _M + r"\b" + _A)
_MESE = re.compile(r"\b(?:a|di|in|mese di|per|tutto|durante|quest[oa']|(?:lo )?(scorso))\s*\b" + _M + r"\b" + _A)
_MESE_CON_ANNO = re.compile(r"\b()" + _M + r"\b(?=\s+(?:\d{4}\b|(?:dell['’]\s?)?anno (?:scorso|passato)))" + _A)
_MESE_NUDO = re.compile(r"\b()" + _M + r"\b" + _A)
_DA_MESE = re.compile(r"\b(?:da|dal mese di) " + _M + r"\b" + _A)
_GIORNO_SETT = re.compile(r"\b(luned[iì]|marted[iì]|mercoled[iì]|gioved[iì]|venerd[iì]|sabato|domenica)\b")
_ANNO = re.compile(r"quest['’ ]?anno")
#: due estremi legati: "dal 20 al 30 dicembre 2025", "da ottobre a novembre", "il 24 e il 25 dicembre"
_COPPIA = re.compile(r"(?:\b(da|dal|dal mese di|tra|fra)\s+(?:il |l['’]\s?)?|\b(dall)['’]\s?|\b)(?:" + _G + r"(?:\s+" + _M + r"\b" + _A + r")?|" + _M + r"\b" + _A + r")"
                     r"(?:\s*-\s*|\s+(e|ed|a|al|all['’]|fino a|fino al|fino all['’])\s*(?:a |al |il |all['’]\s?|l['’]\s?)?)(?:" + _G + r"\s+)?" + _M + r"\b" + _A)


def _giorno(a: int, m: int, g: int):
    try:
        return _dt.date(a, m, g)
    except ValueError:
        return None


def _fine_mese(d: _dt.date) -> _dt.date:
    return (d.replace(day=1) + _dt.timedelta(32)).replace(day=1) - _dt.timedelta(1)


def _anno(detto, m: int, oggi: _dt.date):
    """L'anno esplicito, o None. "Scorso" da solo cambia qualcosa solo per il mese in corso: "a dicembre scorso", detto a dicembre."""
    if not detto:
        return None
    return int(detto) if detto.isdigit() else oggi.year - 1 if "anno" in detto or m == oggi.month else None


def _passata(g: int, m: int, anno, oggi: _dt.date):
    """La data con quel giorno e mese: nell'anno detto, altrimenti la più recente non futura. None se non esiste."""
    if anno is not None:
        return _giorno(anno, m, g)
    possibili = (_giorno(a, m, g) for a in range(oggi.year, oggi.year - 9, -1))      # il 29 febbraio puo' distare otto anni
    return next((d for d in possibili if d and d <= oggi), None)


def _date(da: _dt.date, a: _dt.date) -> Periodo:
    return Periodo("DATE", 1, da.isoformat(), a.isoformat())


def _estremi(k, oggi: _dt.date):
    """I due estremi si risolvono insieme e nell'ordine detto: l'anno di uno vale per l'altro, e un intervallo non si rovescia."""
    dal, dall, g1, m1, a1, solo, a_solo, lega, g2, m2, a2 = k.groups()
    if g1 and not g2:
        return None                                # "il 7 e dicembre": non e' una coppia
    n = lambda g: 1 if g == "primo" else int(g)
    y = MESI.index(m2) + 1; anno2 = _anno(a2, y, oggi); elenco = lega in ("e", "ed") and not (dal or dall)
    x = MESI.index(m1 or solo) + 1 if m1 or solo else None; anno1 = _anno(a1 or a_solo, x, oggi) if x else None
    p, q = n(g1) if g1 else 1, n(g2) if g2 else None
    if elenco and x in (None, y) and q is not None and p > q and anno1 is None:
        p, q = q, p                                # "il 25 e il 24 dicembre" sono due giorni, non un intervallo
    if x is None:
        x = y if p <= q else (y - 2) % 12 + 1      # "dal 28 al 3 gennaio" parte dal mese prima
    dopo = (y, q if q is not None else 32) >= (x, p)       # nello stesso anno la fine viene dopo l'inizio
    if anno1 is None and anno2 is not None:
        anno1 = anno2 if dopo else anno2 - 1
    da = _passata(p, x, anno1, oggi)
    if da is None:
        return Irrisolto("INESISTENTE")
    if anno2 is None:
        anno2 = da.year if dopo else da.year + 1
    a = _giorno(anno2, y, q if q is not None else 1)
    if a is None:
        return Irrisolto("INESISTENTE")
    a = _fine_mese(a) if q is None else a
    return _date(da, a) if da <= a else Irrisolto("ROVESCIATO")


def _uno(trovati, oggi: _dt.date):
    """(giorno, mese, anno) nominati senza legame fra loro: uno solo, o la scelta non spetta al codice."""
    if len({x[:2] for x in trovati}) > 1 or len({x[2] for x in trovati if x[2] is not None}) > 1:
        return Irrisolto("PIU_PERIODI")
    g, m, _ = trovati[0]
    return _passata(g, m, next((x[2] for x in trovati if x[2] is not None), None), oggi) or Irrisolto("INESISTENTE")


def leggi(low: str, oggi: _dt.date, *, mese_nudo: bool = False) -> Periodo | Irrisolto | None:
    """``low``: testo minuscolo. ``mese_nudo``: anche "raccontami dicembre", senza preposizione. None solo se nessun periodo è detto;
    se è detto ma non si può usare, ``Irrisolto``."""
    m = _N_GIORNI.search(low)
    if m:
        n = int(m.group(1)) if m.group(1).isdigit() else NUMERI.get(m.group(1))
        interi = {"giorn": "GIORNI_COMPLETI", "settiman": "SETTIMANE_COMPLETE", "mes": "MESI_COMPLETI"}
        return Periodo((interi if m.group(3) else {"giorn": "ULTIMI_GIORNI", "settiman": "ULTIME_SETTIMANE", "mes": "ULTIMI_MESI"})[m.group(2)], n) if n else Irrisolto("NON_CAPITO")
    m = _ORE.search(low)
    if m:
        n = int(m.group(1)) if m.group(1).isdigit() else NUMERI.get(m.group(1))
        return Periodo("ULTIME_ORE", n) if n else Irrisolto("NON_CAPITO")
    numero = lambda k: (1 if k[0] == "primo" else int(k[0]), MESI.index(k[1]) + 1, _anno(k[2], MESI.index(k[1]) + 1, oggi))
    for m in _COPPIA.finditer(low):
        if m.group(6) and not (m.group(1) or m.group(7) or m.group(11) or mese_nudo or _MESE.search(low[:m.end(6)])):
            continue                               # "aprile e maggio" senza niente che dica un periodo
        p = _estremi(m, oggi)
        if p is not None:
            return Irrisolto("PIU_PERIODI") if _DATA.search(low[:m.start()] + " | " + low[m.end():]) else p
    dette = [numero(k) for k in _DATA.findall(low)]
    date = []
    if dette:
        d = _uno(dette, oggi)
        if isinstance(d, Irrisolto):
            return d
        date.append(d)
    else:
        if re.search(r"\bvigilia\b", low):
            date.append(_passata(24, 12, None, oggi))
        if re.search(r"\b(?:a|di|giorno di) natale\b", low) and "vigilia" not in low:
            date.append(_passata(25, 12, None, oggi))
        if re.search(r"\bsanto stefano\b", low):
            date.append(_passata(26, 12, None, oggi))
    if date:
        if len(date) == 1 and re.search(r"\b(?:dal|dall['’]|da|dopo)(?:\b|(?<=['’]))[^.?!]{0,12}(?:\d|vigilia|natale|santo)", low):
            return Periodo("DA_DATA", 1, date[0].isoformat())
        if len(date) == 1 and re.search(r"\bfino al(?:l['’])? ?\d", low):
            return _date(date[0].replace(day=1), date[0])
        return _date(min(date), max(date))
    m = _DA_MESE.search(low)
    if m:
        d = _uno([(1, MESI.index(m.group(1)) + 1, _anno(m.group(2), MESI.index(m.group(1)) + 1, oggi))], oggi)
        return d if isinstance(d, Irrisolto) else Periodo("DA_DATA", 1, d.isoformat())
    if re.search(r"l['’ ]?altro ?ieri|avantieri", low):
        return Periodo("ALTRO_IERI")
    if re.search(r"settimana (?:scorsa|passata)|(?:scorsa|passata) settimana", low):
        return Periodo("SETTIMANA_SCORSA")
    if "questa settimana" in low:
        return Periodo("QUESTA_SETTIMANA")
    if "settiman" in low:
        return Periodo("ULTIMI_GIORNI", 7)
    if re.search(r"mese (?:scorso|passato)|(?:scorso|passato) mese", low):
        return Periodo("MESE_SCORSO")
    if "questo mese" in low:
        return Periodo("QUESTO_MESE")
    if re.search(r"\bultimo mese\b|\bun mese\b|\bal mese\b", low):
        return Periodo("ULTIMI_MESI", 1)
    mesi = lambda rx: [(1, MESI.index(k[1]) + 1, _anno(k[2] or k[0], MESI.index(k[1]) + 1, oggi)) for k in rx.findall(low)]
    trovati = mesi(_MESE) + mesi(_MESE_CON_ANNO)
    if trovati:
        d = _uno(trovati, oggi)
        return d if isinstance(d, Irrisolto) else Periodo("MESE", 1, d.isoformat())
    if _ANNO.search(low):
        return Periodo("QUESTO_ANNO")
    if re.search(r"\bieri\b", low):
        return Periodo("IERI_E_OGGI" if re.search(r"\boggi\b", low) else "IERI")      # "soggiorno" contiene "oggi"
    if re.search(r"\boggi\b", low):
        return Periodo("OGGI")
    m = _GIORNO_SETT.search(low)
    if m:
        i = [x[:4] for x in GIORNI].index(m.group(1)[:4])
        d = oggi - _dt.timedelta(days=(oggi.weekday() - i) % 7 or 7)
        return _date(d, d)
    if re.search(r"ultimi giorni|questi giorni|ultimamente|ultimo periodo|di recente", low):
        return Periodo("RECENTE")
    trovati = mesi(_MESE_NUDO) if mese_nudo else []
    if not trovati:
        return None
    d = _uno(trovati, oggi)
    return d if isinstance(d, Irrisolto) else Periodo("MESE", 1, d.isoformat())
