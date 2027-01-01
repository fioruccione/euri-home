#!/usr/bin/env python3
"""La sentinella di Euri: ascolta in diretta i sensori in elenco e avvisa sul telefono, solo mentre qualcuno l'ha accesa.

Da Home Assistant legge soltanto (iscrizione ai sensori di casa.json, ``sentinella.sensori``). L'unica cosa che scrive e' un
messaggio verso il webhook locale che lo gira al telefono: non puo' comandare niente. Ascolta solo su 127.0.0.1.
Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
import collections, json, os, re, sys, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

QUI = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [QUI, os.environ.get("HA_PERCEPTION") or os.path.join(QUI, "..", "ha_perception")]
from guardia import Errore, Guardia                        # noqa: E402
from movimenti import GIORNI, Registro, elenco                             # noqa: E402

PORTA = int(os.environ.get("SENTINELLA_PORT", "8823"))
STATO = os.environ.get("SENTINELLA_STATO", os.path.join(QUI, "stato.json"))
MOVIMENTI = os.environ.get("SENTINELLA_MOVIMENTI", os.path.join(os.path.dirname(STATO), "movimenti.db"))
BATTITO = 300
RIPROVA = 15


def nota(x):
    sys.stderr.write("[sentinella] %s %s\n" % (time.strftime("%d/%m %H:%M:%S"), x)); sys.stderr.flush()


class Sentinella:
    def __init__(self, sensori, spedisci, zona="Europe/Rome", file=STATO, orologio=time.time, registro=None):
        self.file, self.orologio, self.spedisci, self.registro = file, orologio, spedisci, registro
        self.lock = threading.RLock(); self.coda = collections.deque(maxlen=200); self.battuto = 0.0
        try:
            with open(file, encoding="utf-8") as f: turno = json.load(f)
        except (OSError, ValueError):
            turno = None
        self.g = Guardia(sensori, zona, turno)
        self.g.riprendi(orologio())
        if self.g.cieca_da is None: self.g.cieca_da = orologio()          # finche' non arriva il primo collegamento

    def _fai(self, azione):
        """Ogni cambiamento: stato su disco e avvisi in coda, insieme."""
        with self.lock:
            era = self.g.attiva
            avvisi = azione(self.orologio())
            for a in avvisi: self.coda.append({"testo": a, "t": self.orologio()})
            if avvisi: nota("%d avvisi in coda" % len(avvisi))
            if self.g.attiva or era: self._salva()
            if era != self.g.attiva: self.battuto = 0.0                   # accesa o spenta: il battito lo dice subito
            return self.g.vista()

    def _salva(self):
        tmp = self.file + ".tmp"
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f: json.dump(self.g.turno, f)
        os.replace(tmp, self.file)

    def _registra(self, azione):
        """Il registro dei movimenti e' un di piu': se si guasta, la sentinella continua ad avvisare."""
        if self.registro is None: return
        try:
            with self.lock: azione(self.registro, self.orologio())
        except Exception as e: nota("registro dei movimenti: %s" % type(e).__name__)

    def accendi(self, chi, fino): return self._fai(lambda t: self.g.accendi(chi, fino, t))
    def spegni(self): return self._fai(lambda t: self.g.spegni(t))

    def collegamento(self, c_e):
        self._registra(lambda r, t: r.collegamento(c_e, t))
        return self._fai(lambda t: self.g.collegamento(c_e, t))

    def pulse(self, i, v, attributi=None):
        self._registra(lambda r, t: r.pulse(i, v, self.g.visti.get(i), self.g._quando(v, t), t))
        return self._fai(lambda t: self.g.pulse(i, v, t, attributi))

    def vista(self):
        with self.lock: return dict(self.g.vista(), in_coda=len(self.coda))

    def giro(self):
        """Ogni pochi secondi: scadenze, consegna in ordine, battito. Un avviso non consegnato resta in coda."""
        self._fai(self.g.tempo)
        self._registra(lambda r, t: r.tempo(t))
        while self.coda:
            m = self.coda[0]
            if not self.spedisci("", {"testo": m["testo"]}): return False
            self.coda.popleft()
        adesso = self.orologio()
        with self.lock: attiva, sana = self.g.attiva, self.g.cieca_da is None or adesso - self.g.cieca_da < BATTITO
        # da spenta un solo battito, per dire a Home Assistant di non aspettarne altri; se e' cieca tace, e Home Assistant avvisa
        if (attiva and sana and adesso - self.battuto >= BATTITO) or (not attiva and self.battuto == 0.0):
            if not self.spedisci("-battito", {"attiva": attiva}): return False
            self.battuto = adesso
        return True


def applica(s, evento):
    """Traduce un messaggio dell'iscrizione di Home Assistant in pulse. ``a`` = valori completi, ``c`` = cambiamenti."""
    for i, v in (evento.get("a") or {}).items():
        s.pulse(i, v.get("s"), v.get("a") or {})
    for i, v in (evento.get("c") or {}).items():
        piu = v.get("+") or {}
        if "s" in piu or s.g.sensori.get(i, {}).get("come") == "attributo":      # se cambia solo un attributo, il valore e' lo stesso
            s.pulse(i, piu.get("s"), piu.get("a") or {})
    for i in evento.get("r") or ():
        s.pulse(i, "unavailable")


def ascolta(s, url, token, ferma=None):
    """Resta collegata; se cade, lo segna e riprova."""
    from websockets.sync.client import connect
    attesa = 2
    while ferma is None or not ferma.is_set():
        try:
            with connect(url.replace("http", "ws", 1) + "/api/websocket", open_timeout=10, ping_interval=20, ping_timeout=20, max_size=4 << 20) as w:
                w.recv(timeout=10); w.send(json.dumps({"type": "auth", "access_token": token()}))
                if json.loads(w.recv(timeout=10)).get("type") != "auth_ok": raise OSError("permesso rifiutato")
                w.send(json.dumps({"id": 1, "type": "subscribe_entities", "entity_ids": list(s.g.sensori)}))
                primo = True
                while ferma is None or not ferma.is_set():
                    try: m = json.loads(w.recv(timeout=5))
                    except TimeoutError: continue
                    if m.get("type") == "result" and not m.get("success"): raise OSError("iscrizione rifiutata")
                    if m.get("type") != "event": continue
                    applica(s, m["event"])
                    if primo:                              # solo adesso si conosce la situazione di partenza
                        s.collegamento(True); primo = False; attesa = 2; nota("collegata, %d sensori" % len(s.g.sensori))
        except Exception as e:                             # rete, riavvio di Home Assistant, messaggio inatteso: si riprova sempre
            s.collegamento(False); nota("collegamento perso: %s" % type(e).__name__)
            time.sleep(attesa); attesa = min(attesa * 2, 60)


def corriere(ha_url, segreto):
    def spedisci(coda, dati):
        try:
            r = urllib.request.Request(ha_url + "/api/webhook/" + segreto + coda, json.dumps(dati).encode(), {"Content-Type": "application/json"}, method="POST")
            return urllib.request.urlopen(r, timeout=10).status == 200
        except OSError as e:                               # mai l'indirizzo nei registri: contiene il segreto
            nota("consegna non riuscita: %s" % type(e).__name__); return False
    return spedisci


def servi(s, porta=PORTA):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        def log_message(self, *a): pass

        def _json(self, codice, x):
            b = json.dumps(x).encode(); self.send_response(codice); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

        def do_GET(self):
            if self.path == "/stato": return self._json(200, s.vista())
            m = re.fullmatch(r"/movimenti\?giorni=(\d{1,2})", self.path)
            if not m or s.registro is None or not 1 <= int(m.group(1)) <= GIORNI: return self._json(404, {"error": "non trovato"})
            with s.lock: s._registra(lambda r, t: r.da is not None and r._allunga(t))         # l'ascolto in corso arriva fino a adesso
            try: self._json(200, elenco(s.registro, s.g.tz, s.orologio(), int(m.group(1))))
            except Exception as e: nota("elenco dei movimenti: %s" % type(e).__name__); self._json(503, {"error": "registro non leggibile"})

        def do_POST(self):
            try:
                d = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 4096)) or b"{}")
                if self.path == "/accendi": return self._json(200, s.accendi(str(d["chi"])[:40], float(d["fino"])))
                if self.path == "/spegni": return self._json(200, s.spegni())
                self._json(404, {"error": "non trovato"})
            except Errore as e: self._json(400, {"error": str(e)})
            except (ValueError, KeyError, TypeError): self._json(400, {"error": "richiesta non valida"})
    return ThreadingHTTPServer(("127.0.0.1", porta), H)


def main():
    import ha_read as h
    with open(os.environ["SENTINELLA_WEBHOOK"], encoding="utf-8") as f: segreto = f.read().strip()
    c = h._casa()["sentinella"]
    try: registro = Registro(MOVIMENTI, c["sensori"])
    except Exception as e: registro = None; nota("senza registro dei movimenti: %s" % type(e).__name__)
    s = Sentinella(c["sensori"], corriere(h.HA_URL, segreto), c.get("zona", "Europe/Rome"), registro=registro)
    threading.Thread(target=ascolta, args=(s, h.HA_URL, h._token), daemon=True).start()
    threading.Thread(target=servi(s).serve_forever, daemon=True).start()
    nota("pronta su 127.0.0.1:%d" % PORTA)
    while True:
        try: ok = s.giro()
        except Exception as e: nota("giro non riuscito: %s" % type(e).__name__); ok = False
        time.sleep(5 if ok else RIPROVA)


if __name__ == "__main__":
    main()
