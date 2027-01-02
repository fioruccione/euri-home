#!/usr/bin/env python3
"""Adattatore no-think Gemma 4 (llama.cpp) per Euri Home: stesso servizio di euri_lfm_server, ma il
prompt lo compone llama-server col template del modello (/apply-template, enable_thinking=false).
Reversibile: vedi ripristina.sh nel backup."""
import http.client, json, os, socket, sys, threading, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("EURI_LFM_REP_PEN", "1.0")      # Gemma: nessuna penalita' di ripetizione
os.environ.setdefault("EURI_LFM_TOP_K", "64")
from urllib.parse import parse_qs, urlparse
import euri_lfm_server as base

base.IM_END, base.IM_START = "<turn|>", "<|turn>"


# Gemma ha una finestra scorrevole: llama-server riprende la lettura solo da punti salvati verso la FINE di una
# richiesta, cioe' dentro la parte che cambia sempre (ora, stato di casa), e rileggerebbe tutto. Leggendo prima la
# sola parte stabile resta un punto anche li'. Ogni punto pesa fino a ~200 MB: accendere solo se gemma4-serve ha
# un tetto basso (--ctx-checkpoints 3).
DUE_PASSI = os.environ.get("EURI_DUE_PASSI", "0") == "1"
TURNO_SISTEMA = "<|turn>system\n"


def parte_stabile(prompt):
    """Regole e conversazione, senza l'ultimo blocco di sistema (cio' che vale adesso). None se non c'e'."""
    i = prompt.rfind(TURNO_SISTEMA)
    return prompt[:i] if i > len(TURNO_SISTEMA) else None


#: mentre si aspettava una lettura della stessa conversazione ne e' partita un'altra: bisogna aspettare anche quella
ANCORA = -1
#: secondi che una domanda aspetta al massimo le letture anticipate, tutte insieme
ATTESA = 15


class Posti:
    """Quale posto di llama-server usare: quello che ha gia' letto questa conversazione. Da solo il server sceglie
    il piu' simile, e siccome tutte cominciano con le stesse regole due persone si ruberebbero il posto."""

    def __init__(self, n):
        self.testi = [""] * n; self.uso = [0] * n; self.occupati = set(); self.ora = 0; self.lock = threading.Lock()
        self.risposte = {}                             # posto -> richiesta a cui si sta rispondendo
        self.letti = [""] * n; self.anticipi = {}      # fin dove e' arrivata una lettura anticipata; quelle in corso, per posto

    def _mie(self, prompt, stabile, chi):
        """Le letture in corso della stessa conversazione ``chi``, e quelle di altri che servono cosi' come sono. Dal solo testo due
        conversazioni appena nate non si distinguono (hanno le stesse regole): ci si affida al testo solo se manca il nome."""
        return [a for a in self.anticipi.values() if prompt.startswith(a.testo) or (
            a.chi == chi if a.chi and chi else a.testo.startswith(stabile) or stabile.startswith(a.testo))]

    def fai_strada(self, prompt, stabile, chi=None, scadenza=None):
        """Una lettura anticipata non deve mai far aspettare per niente: se serve a questa richiesta si aspetta che
        finisca, se riguarda la stessa conversazione ma non serve piu' si ferma; se occupa l'unico posto libero, anche.
        ``scadenza`` (orologio monotono) vale per tutte le attese insieme."""
        scadenza = time.monotonic() + ATTESA if scadenza is None else scadenza
        with self.lock:
            mie = self._mie(prompt, stabile, chi)
            if not mie and len(self.occupati) == len(self.testi):
                mie = list(self.anticipi.values())[:1]
        for a in mie:
            if not prompt.startswith(a.testo):
                a.annulla()
            a.finito.wait(max(0, scadenza - time.monotonic()))

    def _inizio_uguale(self, liberi, stabile, testo):
        """Una conversazione appena nata ha in comune solo le regole. Il posto giusto e' quello dove e' gia' stato letto l'inizio
        di ``testo``, poi quello che ha letto soltanto le regole; mai uno che tiene pronta la lettura di un'altra persona."""
        pronti = [i for i in liberi if self.letti[i] and testo.startswith(self.letti[i])]
        if pronti:
            return max(pronti, key=lambda i: len(self.letti[i]))
        soli = [i for i in liberi if self.testi[i] and stabile.startswith(self.testi[i]) and not self.letti[i]]
        return max(soli, key=lambda i: self.uso[i]) if soli else min(liberi, key=lambda i: self.uso[i])

    def prendi(self, stabile, anticipo=None, testo="", riprova=False, chi=None):
        with self.lock:
            liberi = [i for i in range(len(self.testi)) if i not in self.occupati]
            if riprova and self._mie(testo, stabile, chi):
                return ANCORA
            if not liberi or anticipo and any(r.startswith(testo) for r in self.risposte.values()):
                return None                      # tutti al lavoro: decide il server. Oppure la domanda e' gia' partita: leggere adesso la rallenterebbe
            regole = stabile.find(TURNO_SISTEMA.split("system")[0], 1)       # dove finiscono le regole comuni
            comune = {i: len(os.path.commonprefix([self.testi[i], stabile])) for i in liberi}
            i = max(liberi, key=lambda x: comune[x])
            if regole < 0 or comune[i] <= regole + len(TURNO_SISTEMA):       # nessuno la conosce
                i = self._inizio_uguale(liberi, stabile, testo)
            self.ora += 1; self.uso[i] = self.ora; self.testi[i] = stabile; self.occupati.add(i)
            if anticipo:
                self.anticipi[i] = anticipo
            elif testo:
                self.risposte[i] = testo
            return i

    def presta(self):
        """Il posto libero usato meno di recente, per una domanda breve: la conversazione in corso resta letta."""
        with self.lock:
            liberi = [i for i in range(len(self.testi)) if i not in self.occupati]
            if not liberi:
                return None
            i = min(liberi, key=lambda x: self.uso[x])
            self.testi[i] = self.letti[i] = ""; self.occupati.add(i)
            return i

    def lascia(self, i):
        with self.lock:
            self.occupati.discard(i); self.risposte.pop(i, None); a = self.anticipi.pop(i, None)
        if a:
            a.finito.set()


POSTI = Posti(int(os.environ.get("EURI_POSTI", "2")))      # come -np in gemma4-serve


def leggi(prompt, i, anticipo=None):
    """Fa leggere al posto ``i`` un inizio di prompt, senza scrivere nulla. True se e' arrivato in fondo."""
    try:
        c = http.client.HTTPConnection(base.LLAMA.hostname, base.LLAMA.port or 80, timeout=60)
        try:
            c.request("POST", "/completion", body=json.dumps({"prompt": prompt, "n_predict": 0, "cache_prompt": True,
                      "id_slot": i}).encode("utf-8"), headers={"Content-Type": "application/json"})
            if anticipo:
                anticipo.presa = c.sock
                if anticipo.annullato:
                    return False
            r = c.getresponse(); r.read()
            return r.status == 200 and not (anticipo and anticipo.annullato)
        finally:
            c.close()
    except (OSError, ValueError, AttributeError, http.client.HTTPException) as e:
        if not (anticipo and anticipo.annullato):
            sys.stderr.write("[euri-gemma] primo passo non riuscito: %s\n" % type(e).__name__)
        return False


def prepara(prompt, chi=None):
    """Primo passo: sceglie il posto e legge la parte stabile. Se non riesce non succede nulla: la richiesta
    vera legge tutto, come sempre."""
    stabile = parte_stabile(prompt) if DUE_PASSI else None
    if not stabile:
        return {}
    scadenza = time.monotonic() + ATTESA
    for giro in range(3):
        POSTI.fai_strada(prompt, stabile, chi, scadenza)
        i = POSTI.prendi(stabile, testo=prompt, riprova=giro < 2 and time.monotonic() < scadenza, chi=chi)
        if i != ANCORA:
            break
    if i is None:
        return {}
    letto, POSTI.letti[i] = POSTI.letti[i], ""
    # se la lettura anticipata e' gia' oltre la parte stabile, rileggere quella butterebbe via il resto
    if not (len(letto) >= len(stabile) and prompt.startswith(letto)):
        leggi(stabile, i)
    return {"id_slot": i}


class Anticipo:
    """Una lettura fatta prima che la domanda arrivi: mentre la persona parla, o dopo una risposta."""

    def __init__(self, testo, chi=None):
        self.testo = testo; self.chi = chi; self.presa = None; self.annullato = False; self.finito = threading.Event()

    def annulla(self):
        """Chiudendo il collegamento il motore smette di leggere."""
        self.annullato = True
        try:
            self.presa.shutdown(socket.SHUT_RDWR)
        except (OSError, AttributeError):
            pass


SEGNO = "\u00a7\u00a7DOMANDA\u00a7\u00a7"


def anticipa(messages, solo_conversazione=False, chi=None):
    """Legge cio' che si conosce gia' della prossima richiesta: regole e conversazione, e (se non ``solo_conversazione``)
    anche il blocco di adesso, che dev'essere l'ultimo messaggio. Non toglie mai il posto a chi sta ricevendo una risposta."""
    if not DUE_PASSI or not messages:
        return {"letto": False, "motivo": "spento"}
    if solo_conversazione:
        messages = messages + [{"role": "system", "content": "-"}]
    if messages[-1].get("role") != "system":
        return {"letto": False, "motivo": "manca il blocco di adesso"}
    prompt = build_prompt(messages + [{"role": "user", "content": SEGNO}])
    stabile = parte_stabile(prompt)
    if not stabile or prompt.count(SEGNO) != 1:
        return {"letto": False, "motivo": "forma inattesa"}
    # il blocco di adesso continua con cio' che dipende dalla domanda: ci si ferma prima della sua chiusura
    inizio = stabile if solo_conversazione else prompt[:prompt.rindex(base.IM_END, 0, prompt.index(SEGNO))]
    POSTI.fai_strada(inizio, stabile, chi)
    a = Anticipo(inizio, chi); i = POSTI.prendi(stabile, a, inizio)
    if i is None:
        return {"letto": False, "motivo": "posti occupati"}
    t = time.monotonic(); fatto = False
    try:
        letto, POSTI.letti[i] = POSTI.letti[i], ""
        fatto = letto.startswith(inizio) or ((solo_conversazione or letto.startswith(stabile) or leggi(stabile, i, a)) and leggi(inizio, i, a))
        if fatto:
            POSTI.letti[i] = letto if letto.startswith(inizio) else inizio
    finally:
        POSTI.lascia(i)
    return {"letto": fatto, "secondi": round(time.monotonic() - t, 2)}


def rilascia(aggiunte):
    if "id_slot" in aggiunte:
        POSTI.lascia(aggiunte["id_slot"])


def build_prompt(messages):
    c = http.client.HTTPConnection(base.LLAMA.hostname, base.LLAMA.port or 80, timeout=20)
    try:
        c.request("POST", "/apply-template", body=json.dumps({
            "messages": messages, "chat_template_kwargs": {"enable_thinking": False}}).encode("utf-8"),
            headers={"Content-Type": "application/json"})
        r = c.getresponse(); corpo = r.read()
        if r.status != 200:
            raise OSError("apply-template: HTTP %d" % r.status)
        return json.loads(corpo.decode("utf-8"))["prompt"]
    finally:
        c.close()


INTENTO = (
    "Sei il centralino di un assistente domestico. L'archivio contiene i fatti PASSATI registrati dai sensori di questa casa "
    "(consumi, allarmi, campanello, elettrodomestici, temperature), non la vita delle persone. Il messaggio chiede di raccontare o "
    "valutare che cosa e' successo o com'e' andata IN QUESTA CASA in un periodo passato, oppure se c'e' qualcosa da controllare in "
    "casa? Rispondi SI o NO. NO se la persona racconta qualcosa lei, chiede lo stato di adesso, parla di persone, altri luoghi, "
    "cultura generale o consigli.")


#: una notte o una sera: qui conta anche che cosa facevano le persone in casa, che INTENTO invece esclude
NOTTE = (
    "Sei il centralino di un assistente domestico. L'archivio di casa sa com'e' passata una notte o una sera IN CASA: fino a che o"
    "ra la casa e' rimasta attiva, consumi, campanello, allarmi. Con questo messaggio la persona chiede all'assistente com'e' anda"
    "ta quella notte o quella sera in casa, che cosa ha notato, che cosa e' successo o hanno combinato, oppure fino a che ora c'er"
    "a movimento? Rispondi SI o NO. NO se chiede come ha dormito o come sta l'assistente, se racconta qualcosa lei, saluta, parla "
    "di cibo, programmi, spettacoli, sport o altri luoghi, oppure vuole consigli.")


SEGUITO = (
    "Sei il centralino di un assistente domestico. Si sta parlando di: %s. L'archivio di casa contiene le misure registrate su questo argomento. "
    "Con l'ultimo messaggio la persona chiede all'assistente di guardare, mostrare, riassumere, confrontare o usare quelle misure? Rispondi SI o NO. "
    "NO se racconta o commenta qualcosa, ringrazia, saluta, rimanda, cambia argomento, oppure chiede altro (consigli su acquisti, ricerche su Internet, pratiche).")


def intento(testo, argomento="", prima="", tema=""):
    """"SI" | "NO" | None. Una sola parola obbligata dalla grammatica, a temperatura 0: stessa frase, stessa risposta."""
    i = POSTI.presta()
    if i is None:
        return None
    try:
        c = http.client.HTTPConnection(base.LLAMA.hostname, base.LLAMA.port or 80, timeout=3)
        try:
            c.request("POST", "/v1/chat/completions", json.dumps({
                "messages": [{"role": "system", "content": SEGUITO % argomento if argomento else NOTTE if tema == "notte" else INTENTO}, {"role": "user", "content":
                    "Messaggio di prima: \u00ab%s\u00bb\nUltimo messaggio: \u00ab%s\u00bb" % (prima, testo) if argomento else "Messaggio: \u00ab%s\u00bb" % testo}],
                "temperature": 0, "max_tokens": 2, "id_slot": i, "cache_prompt": True, "grammar": 'root ::= "SI" | "NO"',
                "chat_template_kwargs": {"enable_thinking": False}}).encode("utf-8"), {"Content-Type": "application/json"})
            r = json.loads(c.getresponse().read().decode("utf-8"))["choices"][0]["message"]["content"].strip()
        finally:
            c.close()
        return r if r in ("SI", "NO") else None
    except (OSError, ValueError, LookupError, http.client.HTTPException) as e:
        sys.stderr.write("[euri-gemma] intento non riuscito: %s\n" % type(e).__name__)
        return None
    finally:
        POSTI.lascia(i)


NUMERI = ("id", "id_task", "is_processing", "n_prompt_tokens", "n_prompt_tokens_processed", "n_prompt_tokens_cache")


def posti_motore():
    """I posti del motore per l'indicatore di attivita': solo numeri, mai i testi. None se non si leggono."""
    c = http.client.HTTPConnection(base.LLAMA.hostname, base.LLAMA.port or 80, timeout=3)
    try:
        c.request("GET", "/slots")
        return [dict({k: p.get(k) for k in NUMERI}, next_token=[{"n_decoded": (p.get("next_token") or [{}])[0].get("n_decoded", 0)}])
                for p in json.loads(c.getresponse().read().decode("utf-8"))]
    except (OSError, ValueError, LookupError, TypeError, AttributeError, http.client.HTTPException):
        return None
    finally:
        c.close()


class H(base.H):
    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/slots":
            r = posti_motore()
            return self._json(503 if r is None else 200, r)
        if u.path == "/intento":
            q = parse_qs(u.query)
            r = intento(*((q.get(k) or [""])[0][:n] for k, n in (("testo", 600), ("argomento", 200), ("prima", 300), ("tema", 20))))
            return self._json(200 if r else 503, {"intento": r})
        return super().do_GET()

    def do_POST(self):
        if urlparse(self.path).path != "/anticipa":
            return super().do_POST()
        try:
            d = self._read_json()
            return self._json(200, anticipa(d.get("messages") or [], bool(d.get("solo_conversazione")), base.nome_conversazione(d)))
        except (OSError, ValueError, AttributeError, LookupError, TypeError, http.client.HTTPException) as e:
            sys.stderr.write("[euri-gemma] lettura anticipata non riuscita: %s\n" % type(e).__name__)
            return self._json(503, {"letto": False, "motivo": "non riuscita"})


base.H = H
base.build_prompt, base.prepara, base.rilascia = build_prompt, prepara, rilascia

if __name__ == "__main__":
    sys.stderr.write("[euri-gemma] formato Gemma 4, senza ragionamento\n")
    base.main()
