"""Motore temporale: istanti, durate, intervalli, ordine. Nessuna frase, nessun modello, nessun dominio.

Il chiamante prepara un ``Contesto`` per ogni richiesta: l'istante di riferimento (``ADESSO``), il fuso e i soli
riferimenti che chi chiede puo' vedere. Il contesto non cambia piu' e il motore non legge mai l'orologio: se durante
l'elaborazione passa la mezzanotte, "oggi" resta quello di quando la richiesta e' arrivata.

Dentro si contano microsecondi interi UTC; il fuso serve solo per il calendario. Un riferimento noto solo al minuto o al
giorno e' un intervallo: se la risposta cambia da un estremo all'altro, il motore lo dice invece di scegliere.
Base, unita' e arrotondamento sono obbligatori: nessuna approssimazione implicita.

Solo libreria standard, Python 3.8+. Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from types import MappingProxyType
from typing import Any, Callable, Dict, Iterable, List, Mapping, NamedTuple, Optional, Tuple

ADESSO = "ADESSO"
SEC = 1000000
_FISSE = {"SECONDO": SEC, "MINUTO": 60 * SEC, "ORA": 3600 * SEC}
_CIVILI = ("GIORNO", "SETTIMANA", "MESE", "ANNO")
_CAMPI = ("ANNO", "MESE", "GIORNO", "ORA", "MINUTO", "SECONDO")
_ZERO = datetime(1970, 1, 1)
_US = timedelta(microseconds=1)
_POLITICHE = {"doppia": ("RIFIUTA", ("RIFIUTA", "PRIMA", "SECONDA")), "saltata": ("RIFIUTA", ("RIFIUTA", "AVANTI")),
              "fine_mese": ("RIFIUTA", ("RIFIUTA", "ULTIMO"))}


class Rifiuto(Exception):
    """La richiesta non ha una risposta unica o valida: ``stato`` dice perche'."""

    def __init__(self, stato: str, motivo: str, **altro: Any):
        super().__init__(motivo)
        self.esito = dict(altro, stato=stato, motivo=motivo)


class Zona(NamedTuple):
    """Un fuso: il nome e la funzione che da un istante UTC (microsecondi) ricava lo scostamento locale (microsecondi)."""
    nome: str
    scarto: Callable[[int], int]


class Riferimento(NamedTuple):
    """Un evento fra ``inizio`` e ``ultimo`` compresi (uguali se l'istante e' esatto). ``posto`` vale solo dentro ``serie``."""
    inizio: int
    ultimo: int
    serie: Optional[str] = None
    posto: int = 0


def da_epoch(secondi: float) -> int:
    return int(round(secondi * SEC))


def istante(us: int, serie: Optional[str] = None, posto: int = 0) -> Riferimento:
    return Riferimento(us, us, serie, posto)


def periodo(inizio: int, fine: int, serie: Optional[str] = None, posto: int = 0) -> Riferimento:
    """Evento avvenuto in un momento ignoto di [inizio, fine)."""
    if fine <= inizio:
        raise ValueError("periodo vuoto")
    return Riferimento(inizio, fine - 1, serie, posto)


class Legame(NamedTuple):
    """A che cosa appartiene un dato: la richiesta, il profilo che puo' vederlo, la fotografia dell'archivio da cui viene."""
    richiesta: str
    profilo: str
    fotografia: str


class Contesto(NamedTuple):
    adesso: int
    zona: Zona
    riferimenti: Mapping[str, Riferimento]
    zone: Mapping[str, Zona]
    legame: Optional[Legame] = None
    stesso: Mapping[str, str] = MappingProxyType({})       # nome assegnato -> nome originario dello stesso evento


def contesto(adesso: int, zona: Zona, riferimenti: Optional[Mapping[str, Riferimento]] = None, altre_zone: Tuple[Zona, ...] = (),
             legame: Optional[Legame] = None) -> Contesto:
    """Fotografia di una richiesta: copia i riferimenti, che da qui non cambiano piu'."""
    r = dict(riferimenti or {})
    if ADESSO in r:
        raise ValueError("ADESSO e' riservato")
    r[ADESSO] = istante(adesso)
    return Contesto(adesso, zona, MappingProxyType(r), MappingProxyType({z.nome: z for z in (zona,) + tuple(altre_zone)}), legame)


class Ricerca(NamedTuple):
    """Il risultato intero di una ricerca: candidati e copertura insieme, cosi' non si possono abbinare a quelli di un'altra.

    Lo costruisce solo chi ha cercato, con ``ricerca()``. ``coperti``: i tratti [inizio, fine) in cui sono stati presi TUTTI gli eventi
    del ``criterio``; dove qualcosa puo' mancare (limite raggiunto, elemento non mostrabile, errore) c'e' un buco. Il motore non puo'
    accorgersi di una dichiarazione falsa: quella parte si prova sull'archivio."""
    legame: Legame
    criterio: Tuple[Tuple[str, str], ...]
    richiesto: Tuple[int, int]
    coperti: Tuple[Tuple[int, int], ...]
    candidati: Tuple[Tuple[str, Riferimento], ...]


def ricerca(legame: Legame, criterio: Iterable[Tuple[str, str]], richiesto: Tuple[int, int], coperti: Iterable[Tuple[int, int]],
            candidati: Mapping[str, Riferimento]) -> Ricerca:
    da, a = richiesto; uniti = []  # type: List[Tuple[int, int]]
    for x, y in sorted((max(da, x), min(a, y)) for x, y in coperti):
        if x < y and uniti and x <= uniti[-1][1]:
            uniti[-1] = (uniti[-1][0], max(y, uniti[-1][1]))
        elif x < y:
            uniti.append((x, y))
    return _coerente(Ricerca(legame, tuple(sorted((str(k), str(v)) for k, v in criterio)), (da, a), tuple(uniti), tuple(sorted(candidati.items()))))


def _coerente(r: Ricerca) -> Ricerca:
    da, a = r.richiesto
    if not isinstance(r.legame, Legame) or not all(isinstance(x, tuple) for x in (r.criterio, r.richiesto, r.coperti, r.candidati)) or da >= a:
        raise ValueError("ricerca non valida")
    if any(e.ultimo < da or e.inizio >= a for _, e in r.candidati) or len(dict(r.candidati)) != len(r.candidati):
        raise ValueError("candidati non coerenti col periodo richiesto")
    return r


def assegna(c: Contesto, nome: str, r: Ricerca, quale: str) -> Contesto:
    """Nuovo contesto in cui ``nome`` indica il PRIMO o l'ULTIMO evento della ricerca.

    L'evento lo sceglie il motore fra tutti i candidati: deve essere uno solo e stare per intero nel periodo richiesto. Per il PRIMO
    la ricerca deve coprire senza buchi dall'inizio fino a tutto l'evento, per l'ULTIMO dall'evento alla fine: il resto non puo'
    cambiarlo. Il rifiuto ha un motivo solo, che non dice se manca copertura o se qualcosa non si puo' mostrare."""
    if quale not in ("PRIMO", "ULTIMO"):
        raise ValueError("PRIMO o ULTIMO")
    if nome in c.riferimenti:
        raise ValueError("nome gia' usato")
    _coerente(r)
    if c.legame is None or r.legame != c.legame or any(c.riferimenti.get(n) != e for n, e in r.candidati):
        raise ValueError("ricerca di un'altra richiesta")
    esito = esegui(c, {"op": "ESTREMO", "insieme": [n for n, _ in r.candidati], "quale": quale})
    e = c.riferimenti[esito["rif"]] if esito["stato"] == "OK" else None; da, a = r.richiesto
    if e is None or not (da <= e.inizio and e.ultimo < a) or not any(
            x <= da and e.ultimo < y if quale == "PRIMO" else x <= e.inizio and a <= y for x, y in r.coperti):
        raise ValueError("la ricerca non garantisce un evento unico")
    nomi = dict(c.riferimenti); nomi[nome] = e; stesso = dict(c.stesso); stesso[nome] = _chi(c, esito["rif"])
    return c._replace(riferimenti=MappingProxyType(nomi), stesso=MappingProxyType(stesso))


def _chi(c: Contesto, nome: str) -> str:
    """L'evento indicato da un nome: due nomi dello stesso evento sono lo stesso evento, due eventi con gli stessi limiti no."""
    return c.stesso.get(nome, nome)


def data_locale(us: int, z: Zona) -> date:
    return _locale(us, z).date()


# ------------------------------------------------------------------ calendario
def _locale(us: int, z: Zona) -> datetime:
    return _ZERO + timedelta(microseconds=us + z.scarto(us))


def _conta(d: datetime) -> int:
    return (d - _ZERO) // _US


def _possibili(d: datetime, z: Zona) -> List[int]:
    """Gli istanti in cui l'orologio locale segna ``d``: nessuno (ora saltata), uno, due (ora doppia)."""
    n = _conta(d); largo = 36 * _FISSE["ORA"]
    return sorted({n - s for s in {z.scarto(n - largo), z.scarto(n), z.scarto(n + largo)} if z.scarto(n - s) == s})


def _risolvi(d: datetime, z: Zona, p: Mapping[str, str]) -> Tuple[int, bool]:
    """(istante, aggiustato) di un'ora locale, secondo le scelte dichiarate dal chiamante."""
    u = _possibili(d, z)
    if len(u) == 1:
        return u[0], False
    if u:
        if p["doppia"] == "RIFIUTA":
            raise Rifiuto("AMBIGUO", "ora locale doppia", alternative=u)
        return (u[0] if p["doppia"] == "PRIMA" else u[-1]), False
    if p["saltata"] == "RIFIUTA":
        raise Rifiuto("INESISTENTE", "ora locale saltata")
    n = _conta(d)
    return n - z.scarto(n - 36 * _FISSE["ORA"]), True


def _da_quando(d: datetime, z: Zona) -> int:
    """Il primo istante in cui l'orologio locale segna ``d`` o, se ``d`` e' saltata, la prima ora dopo il salto."""
    u = _possibili(d, z)
    if u:
        return u[0]
    n = _conta(d); a, b = n - 36 * _FISSE["ORA"], n + 36 * _FISSE["ORA"]
    while b - a > 1:
        m = (a + b) // 2
        a, b = (m, b) if _locale(m, z) < d else (a, m)
    return b


def _inizio_giorno(g: date, z: Zona) -> int:
    """Il primo istante di quella data; non sempre e' mezzanotte, e una data intera puo' mancare."""
    return _da_quando(datetime(g.year, g.month, g.day), z)


def _mesi(g: date, n: int) -> Tuple[date, bool]:
    """Stesso giorno, ``n`` mesi dopo; se non c'e', l'ultimo del mese e True."""
    k = g.year * 12 + g.month - 1 + n; a, m = k // 12, k % 12 + 1
    fine = (date(a + (m == 12), m % 12 + 1, 1) - timedelta(1)).day if (a, m) != (9999, 12) else 31
    return date(a, m, min(g.day, fine)), g.day > fine


def _avanza(us: int, n: int, unita: str, z: Zona, p: Mapping[str, str]) -> Tuple[int, bool]:
    if not n:
        return us, False                   # zero passi: anche in un'ora doppia si resta dove si era
    if unita in _FISSE:
        r = us + n * _FISSE[unita]; _locale(r, z)
        return r, False
    d = _locale(us, z)
    if unita in ("GIORNO", "SETTIMANA"):
        g, corto = d.date() + timedelta(n * (7 if unita == "SETTIMANA" else 1)), False
    else:
        g, corto = _mesi(d.date(), n * (12 if unita == "ANNO" else 1))
        if corto and p["fine_mese"] == "RIFIUTA":
            raise Rifiuto("INESISTENTE", "quel giorno manca nel mese di arrivo")
    r, spostato = _risolvi(datetime.combine(g, d.time()), z, p)
    return r, corto or spostato


def _inizio_unita(g: date, unita: str, lunedi: int) -> date:
    if unita == "SETTIMANA":
        return g - timedelta((g.isoweekday() - lunedi) % 7)
    return g.replace(day=1) if unita == "MESE" else g.replace(month=1, day=1) if unita == "ANNO" else g


def _salta_unita(g: date, unita: str, n: int) -> date:
    return g + timedelta(n * (7 if unita == "SETTIMANA" else 1)) if unita in ("GIORNO", "SETTIMANA") else _mesi(g, n * (12 if unita == "ANNO" else 1))[0]


# ------------------------------------------------------------------ operazioni
def _arrotonda(n: int, passo: int, modo: str) -> int:
    """Quante volte ``passo`` sta in ``n`` >= 0. VICINO: a meta' esatta si sale."""
    return n // passo if modo == "DIFETTO" else -(-n // passo) if modo == "ECCESSO" else (2 * n + passo) // (2 * passo)


def _scomponi(n: int, unita: str) -> Dict[str, int]:
    """``n`` gia' multiplo dell'unita': ore, minuti, secondi fino a quella."""
    r = {}
    for u in ("ORA", "MINUTO", "SECONDO"):
        r[u], n = divmod(n, _FISSE[u])
        if u == unita:
            break
    return r


def _misura(da: int, a: int, z: Zona, q: Mapping[str, Any]) -> Dict[str, Any]:
    """Una durata fra due istanti esatti."""
    segno = (a > da) - (a < da); x, y = min(da, a), max(da, a); us = y - x; unita, modo = q["unita"], q["arrotondamento"]
    if q["base"] == "TRASCORSO":
        k = _arrotonda(us, _FISSE[unita], modo) * _FISSE[unita]
        return dict(segno=segno, esatto_us=us, valore=_scomponi(k, unita), esatto=k == us, sotto_unita=0 < us < _FISSE[unita])
    giorni = (_locale(y, z).date() - _locale(x, z).date()).days
    if q["base"] == "DATE":
        giorni = max(0, giorni)            # un salto all'indietro del fuso non conta come data in meno
        return dict(segno=segno if giorni else 0, esatto_us=us, valore={"GIORNO": giorni}, esatto=True, sotto_unita=False)
    giorni = max(0, giorni)
    if giorni and _da_quando(_locale(x, z) + timedelta(giorni), z) > y:
        giorni -= 1                        # l'ultimo giorno non e' compiuto comunque si legga l'orologio
    inizio = _avanza(x, giorni, "GIORNO", z, q)[0]
    if inizio > y and giorni:
        giorni -= 1; inizio = _avanza(x, giorni, "GIORNO", z, q)[0]
    resto = y - inizio
    if unita == "GIORNO":
        # quanto e' lungo il giorno in corso serve solo per sapere se e' oltre la meta'
        su = _arrotonda(resto, _avanza(x, giorni + 1, "GIORNO", z, q)[0] - inizio, modo) if resto and modo == "VICINO" else int(resto > 0 and modo == "ECCESSO")
        return dict(segno=segno, esatto_us=us, valore={"GIORNO": giorni + su}, esatto=not resto, sotto_unita=not giorni and resto > 0)
    k = _arrotonda(resto, _FISSE[unita], modo) * _FISSE[unita]
    esatto = k == resto
    if k > resto and k >= _avanza(x, giorni + 1, "GIORNO", z, q)[0] - inizio:
        giorni, k = giorni + 1, 0          # l'arrotondamento ha completato il giorno
    return dict(segno=segno, esatto_us=us, valore=dict({"GIORNO": giorni}, **_scomponi(k, unita)), esatto=esatto,
                sotto_unita=not giorni and 0 < resto < _FISSE[unita])


def _durata(c: Contesto, q: Mapping[str, Any]) -> Dict[str, Any]:
    fisse = q["unita"] in _FISSE
    if q["unita"] not in _FISSE and q["unita"] != "GIORNO" or q["base"] == "TRASCORSO" and not fisse or q["base"] == "DATE" and fisse:
        raise Rifiuto("NON_VALIDA", "unita' non ammessa per questa base")
    da, a = _rif(c, q["da"]), _rif(c, q["a"]); comune = {k: q[k] for k in ("base", "unita", "arrotondamento")}
    if _chi(c, q["da"]) == _chi(c, q["a"]):
        a = da = istante(da.inizio)        # lo stesso evento: zero, anche se non si sa quando
    lungo = _misura(da.inizio, a.ultimo, c.zona, q)
    if da.inizio == da.ultimo and a.inizio == a.ultimo:
        return dict(comune, **lungo)
    corto = _misura(da.ultimo, a.inizio, c.zona, q)
    if (corto["segno"], corto["valore"]) != (lungo["segno"], lungo["valore"]):
        raise Rifiuto("PRECISIONE_INSUFFICIENTE", "la durata cambia entro l'incertezza dei riferimenti", segno_minimo=corto["segno"],
                      minimo=corto["valore"], segno_massimo=lungo["segno"], massimo=lungo["valore"], **comune)
    return dict(comune, segno=lungo["segno"], valore=lungo["valore"], esatto=False, sotto_unita=corto["sotto_unita"] and lungo["sotto_unita"],
                esatto_us=None)


def _leggi_ora(us: int, z: Zona, unita: str, modo: str) -> Dict[str, Any]:
    d = _locale(us, z); basso = d
    for campo, zero in (("microsecond", 0), ("second", 0), ("minute", 0), ("hour", 0)):
        if unita == {"microsecond": "SECONDO", "second": "MINUTO", "minute": "ORA", "hour": "GIORNO"}[campo]:
            basso = basso.replace(**{campo: zero})
            break
        basso = basso.replace(**{campo: zero})
    resto = _conta(d) - _conta(basso); esatto = not resto
    if unita != "GIORNO":
        us = us - resto + (_FISSE[unita] if _arrotonda(resto, _FISSE[unita], modo) else 0)
        d = _locale(us, z)
    n = {"GIORNO": 3, "ORA": 4, "MINUTO": 5, "SECONDO": 6}[unita]
    return dict(valore=dict(zip(_CAMPI[:n], (d.year, d.month, d.day, d.hour, d.minute, d.second))), giorno_settimana=d.isoweekday(),
                scostamento_min=z.scarto(us) // _FISSE["MINUTO"], doppia=len(_possibili(d, z)) > 1, zona=z.nome, esatto=esatto)


def _torna_indietro(r: Riferimento, z: Zona, unita: str) -> bool:
    """Gli estremi segnano lo stesso valore: dentro ce n'e' un altro, o lo stesso valore vale due momenti diversi?"""
    if unita in _FISSE:
        return r.ultimo - r.inizio >= _FISSE[unita] or z.scarto(r.inizio) != z.scarto(r.ultimo)
    g = _locale(r.inizio, z).date(); mezzanotti = _possibili(datetime(g.year, g.month, g.day), z)
    return _inizio_giorno(g + timedelta(1), z) <= r.ultimo or bool(mezzanotti) and mezzanotti[-1] > r.inizio


def _ora(c: Contesto, q: Mapping[str, Any]) -> Dict[str, Any]:
    if q["unita"] == "GIORNO" and q["arrotondamento"] != "DIFETTO" or q["unita"] not in ("GIORNO",) + tuple(_FISSE):
        raise Rifiuto("NON_VALIDA", "una data non si arrotonda" if q["unita"] == "GIORNO" else "unita' non ammessa")
    z = c.zone.get(q["zona"]) if q["zona"] else c.zona
    if z is None:
        raise Rifiuto("SCONOSCIUTO", "fuso non previsto")
    r = _rif(c, q["rif"]); x, y = (_leggi_ora(u, z, q["unita"], q["arrotondamento"]) for u in (r.inizio, r.ultimo))
    if x["valore"] != y["valore"]:
        raise Rifiuto("PRECISIONE_INSUFFICIENTE", "l'ora cambia entro l'incertezza del riferimento", minimo=x["valore"], massimo=y["valore"])
    if r.inizio != r.ultimo:
        if _torna_indietro(r, z, q["unita"]):
            raise Rifiuto("PRECISIONE_INSUFFICIENTE", "stesso orologio agli estremi, ma non in mezzo", scostamenti=sorted({x["scostamento_min"], y["scostamento_min"]}))
        if x["scostamento_min"] != y["scostamento_min"]:       # la data e' certa, l'ora no
            x.update(scostamento_min=None, doppia=None)
    return dict(x, esatto=x["esatto"] and r.inizio == r.ultimo, unita=q["unita"], arrotondamento=q["arrotondamento"])


def _prima(a: Riferimento, b: Riferimento) -> bool:
    """``a`` viene di sicuro prima di ``b``? Il posto conta solo a parita' di istante e dentro la stessa serie."""
    return a.ultimo < b.inizio or (a[:2] == b[:2] and a.serie is not None and a.serie == b.serie and a.posto < b.posto)


def _insieme(c: Contesto, q: Mapping[str, Any]) -> List[Tuple[str, Riferimento]]:
    n = q["insieme"]
    if len({_chi(c, x) for x in n}) != len(n):
        raise Rifiuto("NON_VALIDA", "riferimento ripetuto")
    return sorted(((x, _rif(c, x)) for x in n), key=lambda x: (x[1][:2], x[1].posto, x[0]))


def _ordina(c: Contesto, q: Mapping[str, Any]) -> Dict[str, Any]:
    """Gruppi in ordine certo; dentro un gruppo l'ordine non si conosce, e i nomi sono solo in ordine alfabetico."""
    gruppi = []  # type: List[List[Tuple[str, Riferimento]]]
    for x in _insieme(c, q):
        if gruppi and not all(_prima(y[1], x[1]) for g in gruppi for y in g):
            i = next(i for i, g in enumerate(gruppi) if not all(_prima(y[1], x[1]) for y in g))
            gruppi[i:] = [[y for g in gruppi[i:] for y in g] + [x]]
        else:
            gruppi.append([x])
    return dict(gruppi=[sorted(n for n, _ in g) for g in gruppi])


def _estremo(c: Contesto, q: Mapping[str, Any]) -> Dict[str, Any]:
    s = _insieme(c, q)
    if not s:
        raise Rifiuto("VUOTO", "nessun riferimento")
    primo = q["quale"] == "PRIMO"
    possibili = [n for n, r in s if not any(_prima(x, r) if primo else _prima(r, x) for _, x in s)]
    if len(possibili) > 1:
        raise Rifiuto("AMBIGUO", "l'ordine non si puo' stabilire", candidati=sorted(possibili))
    r = _rif(c, possibili[0])
    return dict(rif=possibili[0], quale=q["quale"], criterio="SERIE" if sum(x[:2] == r[:2] for _, x in s) > 1 else "ISTANTE")


def _confronta(c: Contesto, q: Mapping[str, Any]) -> Dict[str, Any]:
    a, b = _rif(c, q["a"]), _rif(c, q["b"])
    uguali = _chi(c, q["a"]) == _chi(c, q["b"]) or a.inizio == a.ultimo == b.inizio == b.ultimo and not (_prima(a, b) or _prima(b, a))
    return dict(relazione="SIMULTANEI" if uguali else "PRIMA" if _prima(a, b) else "DOPO" if _prima(b, a) else "INDETERMINATO")


def _intervallo(c: Contesto, q: Mapping[str, Any]) -> Dict[str, Any]:
    """[inizio, fine). COMPLETI: unita' di calendario finite; CORRENTE: quella in corso, fino ad ADESSO; MOBILE: all'indietro da ADESSO."""
    unita, n, modo, z = q["unita"], q["quanti"], q["modo"], c.zona
    if n < 1 or q["salta"] < 0 or not 1 <= q["inizio_settimana"] <= 7:
        raise Rifiuto("NON_VALIDA", "quantita' non ammessa")
    if modo != "COMPLETI" and q["salta"] or modo == "CORRENTE" and n != 1 or modo != "MOBILE" and unita in _FISSE:
        raise Rifiuto("NON_VALIDA", "combinazione non ammessa")
    if modo == "MOBILE":
        return _fascia(_avanza(c.adesso, -n, unita, z, q)[0], c.adesso, None, modo, "TRASCORSO" if unita in _FISSE else "CALENDARIO")
    corrente = _inizio_unita(_locale(c.adesso, z).date(), unita, q["inizio_settimana"]); da_qui = _inizio_giorno(corrente, z)
    if modo == "CORRENTE":
        return _fascia(da_qui, c.adesso, da_qui, modo)
    fine = _salta_unita(corrente, unita, -q["salta"]); inizio = _inizio_giorno(_salta_unita(fine, unita, -n), z)
    return _fascia(inizio, _inizio_giorno(fine, z), None, modo) if modo == "COMPLETI" else _fascia(inizio, c.adesso, da_qui, modo)


def _fascia(inizio: int, fine: int, corrente: Optional[int], modo: str, base: str = "CALENDARIO") -> Dict[str, Any]:
    return dict(inizio=inizio, fine=fine, corrente_da=corrente, modo=modo, base=base, vuoto=inizio == fine)


def _intervallo_date(c: Contesto, q: Mapping[str, Any]) -> Dict[str, Any]:
    a, b = _data(q["da"]), _data(q["a"])
    if b < a:
        raise Rifiuto("NON_VALIDA", "date al contrario")
    r = _fascia(_inizio_giorno(a, c.zona), _inizio_giorno(b + timedelta(1), c.zona), None, "DATE")
    if r["vuoto"]:
        raise Rifiuto("INESISTENTE", "data saltata in quel fuso")
    return r


def _sposta(c: Contesto, q: Mapping[str, Any]) -> Dict[str, Any]:
    r = _rif(c, q["rif"])
    if r.inizio != r.ultimo:
        raise Rifiuto("PRECISIONE_INSUFFICIENTE", "serve un istante esatto")
    us, aggiustato = _avanza(r.inizio, q["quanti"], q["unita"], c.zona, q)
    return dict(istante=us, aggiustato=aggiustato, base="TRASCORSO" if q["unita"] in _FISSE else "CALENDARIO")


def _istante(c: Contesto, q: Mapping[str, Any]) -> Dict[str, Any]:
    g = _data(q["data"]); p = q["ora"].split(":")
    if len(p) not in (2, 3) or not all(len(x) == 2 and x.isascii() and x.isdigit() for x in p):
        raise Rifiuto("NON_VALIDA", "ora non valida")
    n = [int(x) for x in p] + [0]
    if n[0] > 23 or n[1] > 59 or n[2] > 59:
        raise Rifiuto("NON_VALIDA", "ora non valida")
    us, aggiustato = _risolvi(datetime(g.year, g.month, g.day, *n[:3]), c.zona, q)
    return dict(istante=us, aggiustato=aggiustato)


# ------------------------------------------------------------------ contratto
def _rif(c: Contesto, nome: str) -> Riferimento:
    # un riferimento negato e uno mai esistito danno la stessa risposta: la differenza sarebbe gia' una notizia
    if nome not in c.riferimenti:
        raise Rifiuto("SCONOSCIUTO", "riferimento non disponibile")
    return c.riferimenti[nome]


def _data(testo: str) -> date:
    p = testo.split("-")
    if [len(x) for x in p] != [4, 2, 2] or not all(x.isascii() and x.isdigit() for x in p):
        raise Rifiuto("NON_VALIDA", "data non valida")
    try:
        return date(*(int(x) for x in p))
    except ValueError:
        raise Rifiuto("INESISTENTE", "data fuori dal calendario") from None


_OBBLIGO = object()
_UNITA = tuple(_FISSE) + _CIVILI
_ARR = ("DIFETTO", "ECCESSO", "VICINO")
_P = {k: v for k, v in _POLITICHE.items()}
_ORE = {k: _P[k] for k in ("doppia", "saltata")}
#: operazione -> (funzione, {campo: (predefinito, valori ammessi oppure tipo)})
OPERAZIONI = {
    "DURATA": (_durata, dict(_ORE, da=(_OBBLIGO, str), a=(_OBBLIGO, str), base=(_OBBLIGO, ("TRASCORSO", "CALENDARIO", "DATE")),
                             unita=(_OBBLIGO, _UNITA), arrotondamento=(_OBBLIGO, _ARR))),
    "ORA": (_ora, dict(rif=(_OBBLIGO, str), unita=(_OBBLIGO, _UNITA), arrotondamento=(_OBBLIGO, _ARR), zona=("", str))),
    "ORDINA": (_ordina, dict(insieme=(_OBBLIGO, list))),
    "ESTREMO": (_estremo, dict(insieme=(_OBBLIGO, list), quale=(_OBBLIGO, ("PRIMO", "ULTIMO")))),
    "CONFRONTA": (_confronta, dict(a=(_OBBLIGO, str), b=(_OBBLIGO, str))),
    "INTERVALLO": (_intervallo, dict(_P, unita=(_OBBLIGO, _UNITA), quanti=(_OBBLIGO, int), salta=(0, int), inizio_settimana=(1, int),
                                     modo=("COMPLETI", ("COMPLETI", "CORRENTE", "COMPLETI_E_CORRENTE", "MOBILE")))),
    "INTERVALLO_DATE": (_intervallo_date, dict(da=(_OBBLIGO, str), a=(_OBBLIGO, str))),
    "SPOSTA": (_sposta, dict(_P, rif=(_OBBLIGO, str), quanti=(_OBBLIGO, int), unita=(_OBBLIGO, _UNITA))),
    "ISTANTE": (_istante, dict(_ORE, data=(_OBBLIGO, str), ora=(_OBBLIGO, str))),
}


def _valida(richiesta: Any) -> Tuple[Callable, Dict[str, Any]]:
    op = richiesta.get("op") if isinstance(richiesta, Mapping) else None
    if not isinstance(op, str) or op not in OPERAZIONI:
        raise Rifiuto("NON_VALIDA", "operazione sconosciuta")
    fai, campi = OPERAZIONI[op]; q = {}
    if set(richiesta) - set(campi) - {"op"}:
        raise Rifiuto("NON_VALIDA", "campo non previsto")
    for k, (predefinito, ammessi) in campi.items():
        v = richiesta.get(k, predefinito)
        if isinstance(ammessi, tuple):
            buono = isinstance(v, str) and v in ammessi
        else:
            buono = type(v) is ammessi and (ammessi is not list or all(type(x) is str for x in v))
        if v is _OBBLIGO or not buono:
            raise Rifiuto("NON_VALIDA", "campo mancante o non valido: " + k)
        q[k] = v
    return fai, q


def esegui(c: Contesto, richiesta: Any) -> Dict[str, Any]:
    """Una richiesta strutturata -> un esito strutturato. Non solleva mai per colpa della richiesta."""
    op = richiesta.get("op") if isinstance(richiesta, Mapping) else None
    try:
        fai, q = _valida(richiesta)
        return dict(fai(c, q), op=op, stato="OK")
    except Rifiuto as e:
        return dict(e.esito, op=op if isinstance(op, str) and op in OPERAZIONI else None)
    except (OverflowError, ValueError):
        return dict(op=op, stato="NON_VALIDA", motivo="oltre il calendario")
