"""L'argomento in corso: a che cosa si riferisce una frase breve come "tu li puoi vedere?".

Il codice tiene l'argomento e il periodo dei messaggi precedenti della persona (al massimo tre, di mezz'ora: li sceglie chi
chiama). Se la frase dica davvero "guarda quei dati" lo decide ``mem_service``: da solo quando è evidente, altrimenti con un
sì o no del modello. Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import datetime as _dt
import re
from dataclasses import dataclass, replace
from zoneinfo import ZoneInfo

from euri_core.periodi import Irrisolto

from . import day_window
from . import consumi as cs, diario as dr, intenti as it, series_query as sq

BREVE = 12                 # parole: oltre, la frase si spiega da sola
GIORNI = 14                # quanti giorni mostrare, uno per uno, a chi prosegue senza dire un periodo
_LEGA = set("il lo la i gli le l un una di del dello della dei degli delle dell al allo alla ai agli alle all sul sullo sulla sui sugli sulle sull "
            "nel nella con per".split())


def senza_esclusi(testo: str) -> str:
    """"parlavamo di fotovoltaico, non del riscaldamento" -> resta il fotovoltaico: ciò che si esclude non è una richiesta.
    Un "no" in apertura invece corregge verso quello che segue ("no, il riscaldamento")."""
    pezzi = list(re.finditer(r"[\wàèéìòóùú]+", testo or ""))
    togli = []
    for i, m in enumerate(pezzi):
        if m[0].lower() not in ("no", "non", "mica") or i == 0 and m[0].lower() == "no":
            continue
        j = i + 1
        while j < len(pezzi) and pezzi[j][0].lower() in _LEGA:
            j += 1
        # attaccati: una virgola o un punto dopo il "no" aprono un'altra frase
        if i + 1 < j < len(pezzi) and not re.search(r"[^\s'’]", "".join(testo[pezzi[k].end():pezzi[k + 1].start()] for k in range(i, j))):
            togli.append((m.start(), pezzi[j].end()))
    for a, b in reversed(togli):
        testo = testo[:a] + testo[b:]
    return testo


@dataclass(frozen=True)
class Argomento:
    tipo: str                       # "consumi" | "temperatura" | "riscaldamento"
    voci: tuple = ()
    richiesta: object = None        # l'ultima richiesta di dati su questo argomento, se c'è stata

    @property
    def nome(self) -> str:
        return ", ".join(cs.VOCI[v].nome for v in self.voci) if self.voci else {
            "temperatura": "temperature di casa", "riscaldamento": "riscaldamento"}[self.tipo]


def nominato(testo: str) -> Argomento | None:
    """L'argomento detto in questo messaggio."""
    low = senza_esclusi(testo).lower()
    if sq._RE_TEMP.search(low):
        return Argomento("temperatura")
    voci = cs.voci_nominate(low)
    if voci:
        return Argomento("consumi", tuple(voci))
    return Argomento("riscaldamento") if sq._RE_RISC.search(low) else None


def _altro(testo: str, adesso: float) -> bool:
    """Un apparecchio senza contatore o un fatto del diario: è un argomento, ma non di questi."""
    low = testo.lower()
    return bool(cs._APPARECCHIO.search(low)) or dr.riconosci(testo, adesso) is not None


def in_corso(prima, adesso: float) -> Argomento | None:
    """L'argomento dei messaggi precedenti, con zone e periodo aggiornati da chi è venuto dopo ("e in garage?")."""
    for i in range(len(prima) - 1, -1, -1):
        a = nominato(prima[i])
        if a is None:
            if _altro(prima[i], adesso):
                return None
            continue
        t = senza_esclusi(prima[i])
        r = cs.riconosci(t, adesso, prima=tuple(prima[:i])) if a.tipo == "consumi" else sq.riconosci(t, adesso)
        r = r or correzione(prima[i], prima[:i], adesso)
        a = Argomento(a.tipo, a.voci, None if r is None or r.irrisolto else r)
        for dopo in prima[i + 1:]:
            if evidente(dopo, a, adesso):
                r = richiesta(dopo, a, adesso, None)
                a = Argomento(a.tipo, a.voci, a.richiesta if r is None or r.irrisolto else r)
        return a
    return None


def correzione(testo: str, prima, adesso: float, dal: _dt.date | None = None, tz_name: str = sq.ROME):
    """"parlavo del gas, non del riscaldamento": è la domanda di prima, sull'argomento giusto e con lo stesso periodo."""
    pulito = senza_esclusi(testo)
    a = nominato(testo)
    if a is None or pulito == testo or len(it.parole(testo)) > BREVE or not prima:
        return None
    r = getattr(in_corso(prima, adesso), "richiesta", None)
    detto = cs._periodo(pulito.lower(), adesso, tz_name) is not None
    if r is None and not detto and dal is None and a.tipo == "consumi":
        return None                          # finora se ne parlava soltanto: nessun periodo da ripetere
    if r is None or detto:
        return richiesta(pulito, a, adesso, dal, tz_name)
    if a.tipo == "consumi":
        if isinstance(r, cs.RichiestaConsumi):
            return cs.RichiestaConsumi(a.voci, r.da, r.a, r.oggi)
        tz = ZoneInfo(tz_name)
        da, a_, oggi = (_dt.datetime.fromtimestamp(t, tz).date() for t in (r.da, r.a - 1, adesso))
        return cs.RichiestaConsumi(a.voci, da, min(a_, oggi - _dt.timedelta(days=1)), a_ >= oggi)
    if isinstance(r, cs.RichiestaConsumi):
        fine = adesso if r.oggi else day_window(r.a, tz_name).end
        base = sq.riconosci(pulito, adesso, tz_name, tema=a.tipo)
        return base and replace(base, da=day_window(r.da, tz_name).start, a=fine, corrente_da=None)
    return sq.riconosci(pulito, adesso, tz_name, tema=a.tipo, prec=r)


def possibile(testo: str, a: Argomento | None, adesso: float) -> bool:
    """La frase può proseguire l'argomento: è breve e non ne porta uno suo."""
    if a is None or len(it.parole(testo)) > BREVE or nominato(testo) or _altro(testo, adesso) or cs._ADESSO.search(testo.lower()):
        return False
    if "NARRA" in it.leggi(testo).concetti:
        return False
    return a.tipo != "consumi" or not (sq._zone_da_testo(testo) or cs._PARTE_DEL_GIORNO.search(testo.lower()))


def evidente(testo: str, a: Argomento, adesso: float) -> bool:
    """"e in garage?", "e il 24 dicembre?": un luogo o un periodo e nient'altro."""
    if not possibile(testo, a, adesso):
        return False
    luoghi = {p for z in sq.ALIAS for p in it.parole(z)} if a.tipo != "consumi" else set()
    letto = it.leggi(testo, set(dr._NOTE) | luoghi)
    return "?" in testo and not letto.ignote and not letto.concetti & dr._TEMI and bool(
        dr.ha_periodo(testo, adesso) or a.tipo != "consumi" and sq._zone_da_testo(testo))


def richiesta(testo: str, a: Argomento, adesso: float, dal: _dt.date | None, tz_name: str = sq.ROME):
    """I dati da guardare: ciò che la frase dice, il resto dall'argomento. ``dal``: primo giorno in archivio."""
    if a.tipo != "consumi":
        return sq.riconosci(testo, adesso, tz_name, tema=a.tipo, prec=a.richiesta)
    oggi = _dt.datetime.fromtimestamp(adesso, ZoneInfo(tz_name)).date()
    ieri = oggi - _dt.timedelta(days=1)
    p = cs._periodo(testo.lower(), adesso, tz_name)
    if isinstance(p, Irrisolto):
        return cs.RichiestaConsumi(a.voci, None, None, False, irrisolto=p)
    if p is None:
        # chi ha già avuto dei numeri vuole vederci meglio: giorno per giorno. Chi ne parlava soltanto: tutto quello che c'è.
        ultimi = ieri - _dt.timedelta(days=GIORNI - 1)
        p = (min(ultimi, a.richiesta.da) if a.richiesta else dal or ultimi, ieri, True)
    if p[0] > oggi:
        return None
    return cs.RichiestaConsumi(a.voci, p[0], min(p[1], ieri), p[2])
