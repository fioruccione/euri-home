"""Chi puo' entrare: profili, PIN, telefoni che restano collegati. Solo stdlib.

- I PIN non stanno in chiaro: sale + PBKDF2. Con 4 cifre chi ha il file li ritrova comunque provandoli
  tutti, quindi il file resta 600; la difesa vera dalla rete e' il blocco dopo i tentativi sbagliati.
- Dei telefoni ricordati si salva solo l'impronta della chiave, mai la chiave.
- Un profilo non si cancella, si disattiva: la sua chiave e' il nome con cui l'archivio tiene i ricordi,
  e riusarla darebbe a un'altra persona la memoria di chi c'era prima.
"""
import hashlib, hmac, json, os, re, secrets, threading, time, unicodedata

LIVELLI = ("admin", "adult", "limited", "guest")
DURATA = 90 * 86400.0          # un telefono ricordato scade dopo 90 giorni senza usarlo
GIRI = 120000
TENTATIVI = 5
_RISERVATE = ("euri", "ricordi", "casa", "home", "system", "assistant", "user")


class Errore(Exception):
    def __init__(self, codice, testo):
        Exception.__init__(self, testo); self.codice = codice


def _leggi(percorso, vuoto):
    try:
        with open(percorso, encoding="utf-8") as f:
            o = json.load(f)
        return o if isinstance(o, dict) else vuoto
    except FileNotFoundError:
        return vuoto


def _scrivi(percorso, dati):
    tmp = percorso + ".nuovo"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(dati, f, ensure_ascii=False, indent=1); f.flush(); os.fsync(f.fileno())
    os.chmod(tmp, 0o600); os.replace(tmp, percorso)


def _sigilla(pin):
    sale = secrets.token_hex(16)
    return "%d$%s$%s" % (GIRI, sale, hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(sale), GIRI).hex())


def _combacia(pin, sigillo):
    try:
        giri, sale, atteso = sigillo.split("$")
        return hmac.compare_digest(hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(sale), int(giri)).hex(), atteso)
    except (ValueError, AttributeError):
        return False


def impronta(token):
    return hashlib.sha256(token.encode()).hexdigest()


def dispositivo(ua):
    for segno, nome in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Macintosh", "Mac"),
                        ("Windows", "PC Windows"), ("Linux", "PC Linux")):
        if segno in (ua or ""):
            return nome
    return "altro dispositivo"


def pin_valido(pin):
    pin = str(pin or "").strip()
    if not re.fullmatch(r"[0-9]{4,8}", pin):
        raise Errore(400, "il PIN deve avere da 4 a 8 cifre")
    if len(set(pin)) == 1 or pin in "0123456789" or pin in "9876543210":
        raise Errore(400, "PIN troppo facile: evita cifre uguali o in fila")
    return pin


def nome_valido(nome):
    nome = " ".join(str(nome or "").split())
    if not 2 <= len(nome) <= 24 or not re.fullmatch(r"[^\W\d_][\w '.-]*", nome):
        raise Errore(400, "il nome deve avere da 2 a 24 lettere")
    return nome


class Accessi:
    def __init__(self, profili, sessioni, orologio=time.time):
        self.f_profili, self.f_sessioni, self.ora = profili, sessioni, orologio
        self.lock = threading.RLock(); self._sbagliati = {}
        self._epoche = {}              # profilo -> quante volte e' stato scollegato: una sessione vecchia non vale piu'
        self.profili = _leggi(profili, {})
        self.ricordati = _leggi(sessioni, {})
        if any("pin" in v for v in self.profili.values()):          # vecchio formato, PIN in chiaro
            for v in self.profili.values():
                if "pin" in v:
                    v["pin_hash"] = _sigilla(str(v.pop("pin")))
            _scrivi(self.f_profili, self.profili)

    # ------------------------------------------------------------ entrare
    def attivi(self):
        with self.lock:
            return [(k, dict(v)) for k, v in self.profili.items() if v.get("attivo", True)]

    def verifica(self, chiave, pin, da):
        """Profilo se il PIN e' giusto. Dopo TENTATIVI errori quel dispositivo aspetta, sempre di piu'."""
        k = (da, chiave if chiave in self.profili else "?")
        with self.lock:
            n, fino = self._sbagliati.get(k, (0, 0.0))
            if self.ora() < fino:
                raise Errore(429, "troppi tentativi: riprova tra qualche minuto")
            # il tentativo si conta prima della verifica: richieste in parallelo non lo aggirano
            n += 1
            self._sbagliati[k] = (n, self.ora() + min(3600, 60 * 2 ** (n - TENTATIVI)) if n >= TENTATIVI else 0.0)
            prof = self.profili.get(chiave)
            sigillo = prof.get("pin_hash") if prof and prof.get("attivo", True) else None
        if not _combacia(str(pin or "").strip(), sigillo or "%d$00$00" % GIRI):
            return None
        with self.lock:
            self._sbagliati.pop(k, None)
        return dict(prof)

    # ------------------------------------------------- telefoni ricordati
    def epoca(self, chiave):
        with self.lock:
            return self._epoche.get(chiave, 0)

    def ricorda(self, token, chiave, ua, epoca=None):
        with self.lock:
            if epoca is not None and epoca != self._epoche.get(chiave, 0):
                return False           # scollegato mentre entrava
            t = self.ora()
            self.ricordati = {h: s for h, s in self.ricordati.items() if t - s["visto"] < DURATA}
            self.ricordati[impronta(token)] = {"profilo": chiave, "creato": t, "visto": t, "dispositivo": dispositivo(ua)}
            _scrivi(self.f_sessioni, self.ricordati)
            return True

    def riprendi(self, token):
        """(chiave, profilo) di un telefono ricordato, se ancora valido."""
        with self.lock:
            s = self.ricordati.get(impronta(token)); t = self.ora()
            if not s or t - s["visto"] >= DURATA:
                return None
            prof = self.profili.get(s["profilo"])
            if not prof or not prof.get("attivo", True) or prof.get("level") == "guest":
                return None
            if t - s["visto"] > 3600:
                s["visto"] = t; _scrivi(self.f_sessioni, self.ricordati)
            return s["profilo"], dict(prof)

    def dimentica(self, token):
        with self.lock:
            if self.ricordati.pop(impronta(token), None):
                _scrivi(self.f_sessioni, self.ricordati)

    def _scollega(self, chiave, tranne=None):
        tieni = impronta(tranne) if tranne else None
        self._epoche[chiave] = self._epoche.get(chiave, 0) + 1
        self.ricordati = {h: s for h, s in self.ricordati.items() if s["profilo"] != chiave or h == tieni}
        _scrivi(self.f_sessioni, self.ricordati)

    # -------------------------------------------------------- gestione
    def elenco(self):
        with self.lock:
            t = self.ora()
            return [{"key": k, "display": v.get("display", k), "level": v.get("level", "guest"), "attivo": v.get("attivo", True),
                     "dispositivi": sorted(({"nome": s["dispositivo"], "visto": s["visto"]} for s in self.ricordati.values()
                                            if s["profilo"] == k and t - s["visto"] < DURATA), key=lambda s: -s["visto"])}
                    for k, v in self.profili.items()]

    def gestisci(self, io, azione, d, token, epoca=None):
        """Una modifica dell'amministratore ``io``. Rende la chiave del profilo da scollegare, o None."""
        with self.lock:
            # ricontrollato qui, sotto lo stesso blocco: nel frattempo un altro puo' averlo scollegato
            chi = self.profili.get(io) or {}
            if chi.get("level") != "admin" or not chi.get("attivo", True) or (
                    epoca is not None and epoca != self._epoche.get(io, 0)):
                raise Errore(403, "non autorizzato")
            nuovi = json.loads(json.dumps(self.profili)); k = str(d.get("key") or "")
            if azione == "aggiungi":
                nome = nome_valido(d.get("display")); livello = d.get("level"); self._nome_libero(nome, None)
                if livello not in LIVELLI:
                    raise Errore(400, "tipo di profilo sconosciuto")
                base = re.sub(r"[^a-z0-9]+", "", unicodedata.normalize("NFD", nome.lower()).encode("ascii", "ignore").decode()) or "profilo"
                k = base; n = 2
                while k in nuovi or k in _RISERVATE:
                    k = "%s%d" % (base, n); n += 1
                nuovi[k] = {"display": nome, "level": livello, "pin_hash": _sigilla(pin_valido(d.get("pin")))}
                self._salva(nuovi); return None
            if k not in nuovi:
                raise Errore(404, "profilo inesistente")
            p = nuovi[k]
            if azione == "pin":
                p["pin_hash"] = _sigilla(pin_valido(d.get("pin")))
            elif azione == "nome":
                p["display"] = nome_valido(d.get("display")); self._nome_libero(p["display"], k)
                self._salva(nuovi); return None
            elif azione == "livello":
                if d.get("level") not in LIVELLI:
                    raise Errore(400, "tipo di profilo sconosciuto")
                if k == io:
                    raise Errore(400, "non puoi togliere a te stesso l'amministrazione")
                p["level"] = d["level"]
            elif azione == "disattiva":
                if k == io:
                    raise Errore(400, "non puoi disattivare il tuo profilo")
                p["attivo"] = False
            elif azione == "riattiva":
                p["attivo"] = True
            elif azione != "scollega":
                raise Errore(400, "azione sconosciuta")
            if azione != "scollega":
                self._salva(nuovi)
            self._scollega(k, tranne=token if k == io else None)
            return k

    def _nome_libero(self, nome, tranne):
        if any(v.get("display", k).lower() == nome.lower() for k, v in self.profili.items() if k != tranne):
            raise Errore(400, "c'è già un profilo con questo nome")

    def _salva(self, nuovi):
        _scrivi(self.f_profili, nuovi); self.profili = nuovi
