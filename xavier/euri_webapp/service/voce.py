#!/usr/bin/env python3
"""Parlare con Euri: la voce e' un altro modo di scrivere nella stessa chat, con la stessa sessione e gli stessi permessi.

L'audio passa solo in memoria e solo fra programmi di questo computer. Spento se mancano EURI_ASCOLTO ed EURI_PAROLA
(gli indirizzi locali del riconoscitore e della sintesi). Stdlib, Python 3.8."""
import http.client, json, os, re, threading, time, unicodedata, uuid
from urllib.parse import urlparse

ASCOLTO, PAROLA = (urlparse(os.environ.get(k, "")) for k in ("EURI_ASCOLTO", "EURI_PAROLA"))
LIVELLI = ("admin", "adult", "limited")     # la famiglia: ospiti e livelli sconosciuti no
AUDIO_MAX = 16000 * 2 * 25                  # 25 secondi a 16 kHz
FRESCA = 45                                 # secondi per cui vale lo stato della casa letto quando si comincia a parlare
ATTESA_DETTO = 180                          # poi si considera ascoltata tutta
#: in coda a cio' che Euri aveva detto quando l'hanno interrotta: quello che precede e' stato ascoltato e vale
FERMATA = " […qui la persona ha interrotto Euri]"


def attiva():
    return bool(ASCOLTO.hostname and PAROLA.hostname)


def permessa(s):
    return attiva() and s["level"] in LIVELLI


def _chiedi(dove, via, corpo, tipo, timeout):
    c = http.client.HTTPConnection(dove.hostname, dove.port or 80, timeout=timeout)
    try:
        c.request("POST", via, corpo, {"Content-Type": tipo}); r = c.getresponse(); x = r.read()
        if r.status != 200:
            raise OSError("voce: HTTP %d" % r.status)
        return x
    finally:
        c.close()


def trascrivi(wav):
    return " ".join(json.loads(_chiedi(ASCOLTO, "/testo", wav, "audio/wav", 30).decode("utf-8"))["testo"].split())[:600]


_UNITA = ((r"\bkWh\b", "chilowattora"), (r"\bkW\b", "chilowatt"), (r"\bW\b", "watt"), (r"°\s*C\b", "gradi"), (r"°", " gradi"), (r"\bkm/h\b", "chilometri all'ora"), (r"€", " euro"))


def pronuncia(t):
    """Cio' che la sintesi leggerebbe male: decimali, orari, unita', segni di impaginazione."""
    t = re.sub(r"https?://\S+", "", t); t = re.sub(r"[*`_#]+", "", t)
    t = re.sub(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", lambda m: m[1] + (" in punto" if m[2] == "00" else " e " + m[2].lstrip("0")), t)
    t = re.sub(r"(\d)\.(\d{1,2})(?!\d)", r"\1,\2", t); t = re.sub(r"(\d),0\b", r"\1", t); t = re.sub(r"\s*%", " per cento", t)
    for a, b in _UNITA:
        t = re.sub(a, b, t)
    # faccine, disegni e i segni che li compongono: sullo schermo restano, la sintesi ne leggerebbe il nome
    t = "".join(" " if unicodedata.category(c) in ("So", "Sk", "Cn", "Cs") or c in "\u200d\ufe0f\u20e3" else c for c in t)
    return " ".join(t.split())


def sintetizza(frase):
    return _chiedi(PAROLA, "/voce", json.dumps({"testo": pronuncia(frase)}).encode("utf-8"), "application/json", 30)


_FINE = re.compile(r"[.!?…]+[\"»”)]*(?=\s)|\n+")


def frasi(testo):
    """Il filtro delle promesse consegna gia' frasi intere: qui si separano quando ne arrivano piu' d'una."""
    pezzi = []; da = 0
    for m in _FINE.finditer(testo):
        pezzi.append(testo[da:m.end()]); da = m.end()
    pezzi.append(testo[da:])
    pezzi = [re.sub(r"^\s*(?:[-*•]|#+)\s+", "", p).strip() for p in pezzi]
    return [p for p in pezzi if any(c.isalnum() for c in p)]


class Turno:
    """Una risposta detta a voce. Entra in memoria quando si sa quanto ne e' stato ascoltato, una volta sola."""

    def __init__(self, ricorda):
        self.id = uuid.uuid4().hex; self.frasi = []; self.ricorda = ricorda; self.scambio = None
        self.udite = None; self.finito = self.chiuso = False; self.lock = threading.Lock(); self.sveglia = None

    def finisci(self, *scambio):
        """La risposta e' stata scritta (o fermata): ``scambio`` = messaggio, testo, esito, ora, testimone."""
        with self.lock:
            self.scambio = scambio; self.finito = True
            if self.udite is None and not self.chiuso:
                self.sveglia = threading.Timer(ATTESA_DETTO, self.chiudi); self.sveglia.daemon = True; self.sveglia.start(); return
        self.chiudi()

    def detto(self, n):
        with self.lock:
            if self.udite is None:
                self.udite = max(0, n)
            if not self.finito:
                return
        self.chiudi()

    def chiudi(self):
        with self.lock:
            if self.chiuso or not self.finito:
                return
            self.chiuso = True
            if self.sveglia: self.sveglia.cancel()
            msg, testo, esito, t, testimone = self.scambio
            if self.udite is not None and (self.udite < len(self.frasi) or esito in ("cancel", "error")):
                if self.udite:                 # il resto non l'ha sentito nessuno
                    testo, esito = " ".join(self.frasi[:self.udite]) + FERMATA, "stop"
                else:
                    esito = "cancel"
        self.ricorda(msg, testo, esito, t, testimone)
