"""Verifica deterministica di una narrazione contro il contratto di ``series_query``.

Non basta che i numeri della risposta esistano: ogni valore deve essere attribuito alla SUA
entità e alla SUA grandezza. Per ogni numero con unità (°C, ore, %) si cercano l'ambiente e la
grandezza a cui il testo lo lega e lo si confronta con il valore calcolato dal codice.

Esiti: ``corretto`` | ``entita_errata`` (vero, ma di un altro ambiente) | ``grandezza_errata``
(giusto ambiente, altra grandezza) | ``fascia_errata`` (altra fascia oraria) | ``ambiguo`` (il testo non dice di quale ambiente) |
``attuale`` (presente nello STATO CASA, non nello storico) | ``sconosciuto`` (inventato).
È un'euristica sul testo: serve alle prove, non sostituisce la lettura dei casi segnalati.

Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..casa import CASA

_NUM = re.compile(r"(?<![\w.,/:])(\d+(?:[.,]\d+)?)\s*(°\s*C?|gradi|%|ore\b|h\b)?", re.IGNORECASE)
#: una lista "min 19,9 / max 27,0 °C" o "12 su 42 ore" porta l'unità solo in fondo
_GRANDEZZE = (
    ("minimo", r"minim|\bmin\b"), ("massimo", r"massim|\bmax\b|picc"),
    ("setpoint", r"(?:setpoint|impostat\w*|target)(?:\s*\([^)]*\))?(?:\W{0,3}medi[ao])?"), ("copertura", r"copertura"),
    ("richiesta", r"richiest|chiamata|domanda di calore"),
    ("sopra", r"sopra|superior|oltre"), ("sotto", r"sotto|inferior"),
    ("media", r"medi[ao]|temperatura rilevata"),
)
_AMBIENTI = {k: z["nel_testo"] for k, z in CASA["zone"].items()}
_FASCE = {"notte": r"\bnott", "mattina": r"mattin", "pomeriggio": r"pomerig", "sera": r"\bsera"}
#: righe dello STATO CASA che appartengono a ciascun ambiente
_CASA = {k: z["nello_stato"] for k, z in CASA["zone"].items() if z.get("nello_stato")}
_ADESSO = re.compile(r"\badesso\b|\bora\b|attual|in questo momento|stato casa", re.IGNORECASE)


@dataclass(frozen=True)
class Rilievo:
    valore: float
    unita: str
    zona: str | None
    grandezza: str | None
    esito: str
    frase: str


def valori_attesi(dati: dict) -> dict:
    """{zona: {grandezza: {valori arrotondati come nel blocco}}}"""
    out = {}
    for z in dati.get("risultati", []):
        if not z.get("disponibile", True):
            continue
        g: dict[str, set] = {}

        def metti(nome, v, dec=1):
            if v is not None:
                g.setdefault(nome, set()).update({round(float(v), dec), float(round(float(v)))}
                                                 if dec else {float(round(float(v)))})
        t = z if "media" in z else z.get("temperatura", {})
        for k in ("media", "minimo", "massimo"):
            if t.get(k):
                metti(k, t[k]["valore"])
        if t.get("copertura") is not None:
            metti("copertura", t["copertura"] * 100, 0)
        if "setpoint_medio" in z:
            metti("setpoint", z["setpoint_medio"]["valore"])
            metti("copertura", z["copertura"]["setpoint"] * 100, 0)
            s = z["superamento_target"]
            metti("sopra", s["ore_sopra"]["valore"], 0)
            metti("sotto", s["ore_sotto"]["valore"], 0)
            metti("totale", s["confronti"], 0)
            metti("richiesta", z["richiesta_calore"]["valore"], 1)
            metti("cambi", z["cambi_setpoint"], 0)
        for f in (z.get("fasce") or {}).values():
            if "ore_sopra_target" in f:
                metti("sopra", f["ore_sopra_target"], 0)
                metti("sotto", f.get("ore_sotto_target"), 0)
                metti("totale", f["confronti"], 0)
                metti("media", f.get("temperatura_media"))
                metti("setpoint", f.get("setpoint_medio"))
            else:
                metti("media", f["media"])
        out[z["zona"]] = g
    return out


def valori_fascia(dati: dict) -> dict:
    """{zona: {fascia: valori di quella fascia}}"""
    out = {}
    for z in dati.get("risultati", []):
        for n, f in (z.get("fasce") or {}).items():
            vs = {round(float(v), 1) for k, v in f.items()
                  if k in ("media", "temperatura_media", "setpoint_medio", "ore_sopra_target",
                           "ore_sotto_target", "confronti") and v is not None}
            out.setdefault(z["zona"], {})[n] = vs
    return out


def _numeri(testo: str) -> set:
    return {float(x.replace(",", ".")) for x in re.findall(r"\d+(?:[.,]\d+)?", testo)}


def _ultima(testo: str, schemi) -> str | None:
    """Nome dello schema la cui occorrenza è più vicina alla fine del testo."""
    best, pos = None, -1
    for nome, rx in schemi:
        for m in re.finditer(rx, testo, re.IGNORECASE):
            if m.end() > pos:
                best, pos = nome, m.end()
    return best


def verifica(risposta: str, dati: dict, stato_casa: str = "") -> list[Rilievo]:
    attesi = valori_attesi(dati)
    per_fascia = valori_fascia(dati)
    attuali = _numeri(stato_casa)
    attuali_zona = {z: _numeri(" ".join(re.findall(rx, stato_casa))) for z, rx in _CASA.items()}
    out, zona_titolo, fascia_titolo = [], None, None
    for riga in risposta.splitlines():
        pulita = riga.replace("*", "").replace("\u202f", " ")
        zone_riga = [z for z, rx in _AMBIENTI.items() if re.search(rx, pulita, re.IGNORECASE)]
        if len(zone_riga) == 1:
            zona_titolo = zone_riga[0]           # titolo o voce: vale per le righe che seguono
        elif len(zone_riga) > 1 or re.match(r"\s*#", riga):
            zona_titolo = None if len(zone_riga) != 1 else zona_titolo
        fasce_riga = [f for f, rx in _FASCE.items() if re.search(rx, pulita, re.IGNORECASE)]
        if len(fasce_riga) == 1:
            fascia_titolo = fasce_riga[0]
        elif zone_riga or re.search(r"total|complessiv|\bin (ogni|tutte)", pulita, re.IGNORECASE):
            fascia_titolo = None
        for m in _NUM.finditer(pulita):
            v = float(m.group(1).replace(",", "."))
            unita = (m.group(2) or "").replace(" ", "").lower()
            dopo = pulita[m.end():m.end() + 45]
            if not unita:
                # unità ereditata: "min 19,9 / max 27,0 °C", "12 su 42 ore", "12/42 ore"
                e = re.match(r"\s*(?:/|–|-|su|e|a|,|;|\(|\)|min\w*|max|massim\w*|\s)+\d+(?:[.,]\d+)?\s*"
                             r"(°\s*C?|ore\b|h\b)", dopo, re.IGNORECASE)
                if not e:
                    continue
                unita = e.group(1).replace(" ", "").lower()
            tipo = "%" if unita == "%" else "h" if unita in ("ore", "h") else "°"
            prima = pulita[:m.start()]
            frase = re.split(r"(?<=[.;])\s", prima)[-1]
            z = _ultima(frase, _AMBIENTI.items()) or _ultima(prima, _AMBIENTI.items()) or zona_titolo
            amm = {"%": {"copertura"}, "h": {"richiesta", "sopra", "sotto"},
                   "°": {"media", "minimo", "massimo", "setpoint"}}[tipo]
            schemi = [(n, rx) for n, rx in _GRANDEZZE if n in amm]
            coda = re.split(r"[.;,\d]|\be\b", dopo)[0]
            # "55 ore sopra": per le ore la grandezza di solito segue il numero
            g = (_ultima(coda, schemi) if tipo == "h" else None) or _ultima(frase, schemi) \
                or _ultima(coda, schemi)
            if g == "media" and re.search(r"(range|\btra\b|\bda\b|intervallo)[^;.]*$", frase[-30:], re.I):
                g = None
            nomi = amm | ({"totale"} if tipo == "h" else set())
            dove = {k for k, q in attesi.items() if any(v in q.get(n, ()) for n in nomi)}
            if z in dove:
                giusto = g is None or v in attesi[z].get(g, ()) or v in attesi[z].get("totale", ()) \
                    and tipo == "h"
                esito = "corretto" if giusto else "grandezza_errata"
                vicina = _ultima(frase, _FASCE.items())
                f = vicina or fascia_titolo
                pf = per_fascia.get(z, {})
                if f in pf and v not in pf[f] and (vicina or v in set().union(*pf.values())):
                    esito = "fascia_errata"
            elif z is None and dove:
                esito = "corretto" if dove == set(attesi) else "ambiguo"
            elif v in attuali and (_ADESSO.search(pulita) or not dove):
                esito = "entita_errata" if attuali_zona.get(z) and v not in attuali_zona[z] else "attuale"
            elif dove:
                esito = "entita_errata"
            else:
                esito = "sconosciuto"
            out.append(Rilievo(v, tipo, z, g, esito, pulita.strip()[:160]))
    return out


def copertura_entita(rilievi, dati: dict) -> dict:
    """Per ogni ambiente disponibile: quante sue misure sono state riportate correttamente."""
    return {z: sum(1 for r in rilievi if r.zona == z and r.esito == "corretto")
            for z in valori_attesi(dati)}
