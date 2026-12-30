#!/usr/bin/env python3
"""Pagina di configurazione di Euri Home, solo in locale. Legge Home Assistant senza comandare nulla e scrive soltanto nella propria cartella.

    python3 -m configura.servizio CARTELLA [--porta 8830] [--ha-url URL --ha-token-file FILE]
"""
import argparse, hmac, json, os, secrets, shutil, sys, time, urllib.error, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock

from . import casa

QUI = os.path.dirname(os.path.abspath(__file__))
FILE = {"/": ("pagina.html", "text/html"), "/pagina.js": ("pagina.js", "text/javascript"), "/pagina.css": ("pagina.css", "text/css")}
# Un solo modello fisso, in sola lettura. Niente valori: solo nomi, tipi e posizione.
ELENCO = """{% set ns=namespace(l=[]) %}{% for s in states %}{% set d=device_id(s.entity_id) %}{% set ns.l=ns.l+[{"e":s.entity_id,"c":s.attributes.get("device_class"),"d":d,
"dn":(device_attr(d,"name_by_user") or device_attr(d,"name")) if d else none,"a":area_name(s.entity_id),"h":is_hidden_entity(s.entity_id),"n":s.name if s.domain=="person" else none}] %}{% endfor %}{{ns.l|tojson}}"""
AREE = """{% set ns=namespace(l=[]) %}{% for a in areas() %}{% set ns.l=ns.l+[area_name(a)] %}{% endfor %}{{ns.l|tojson}}"""
PIANI = """{% set ns=namespace(l=[]) %}{% for f in floors() %}{% set ns.l=ns.l+[{"nome":floor_name(f),"aree":floor_areas(f)|map("area_name")|list}] %}{% endfor %}{{ns.l|tojson}}"""


class Errore(Exception):
    pass


class SenzaRinvii(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):           # un rinvio porterebbe il token altrove
        return None


def modello(url, token, testo):
    r = urllib.request.Request(url + "/api/template", json.dumps({"template": testo}).encode(), {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({}), SenzaRinvii).open(r, timeout=30) as f:
            return json.loads(f.read(20_000_000).decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise Errore("Home Assistant non accetta il token." if e.code in (401, 403) else "Home Assistant ha risposto con un errore (%d)." % e.code)
    except (OSError, ValueError):
        raise Errore("Non riesco a leggere Home Assistant a questo indirizzo.")


def leggi_casa(url, token):
    entita, aree = modello(url, token, ELENCO), modello(url, token, AREE)
    try:
        piani = modello(url, token, PIANI)
    except Errore:                              # versioni di Home Assistant senza piani
        piani = []
    return dict(trovati=casa.raggruppa(entita), aree=aree, piani=piani, persone=[x["n"] for x in entita if x["e"].startswith("person.")], quando=int(time.time()), elementi=len(entita))


class Archivio:
    def __init__(self, cartella):
        self.d = os.path.abspath(cartella); self.blocco = Lock()
        os.makedirs(os.path.join(self.d, "versioni"), mode=0o700, exist_ok=True); os.chmod(self.d, 0o700)

    def leggi(self, n):
        try:
            with open(os.path.join(self.d, n), encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return None

    def testo(self, n):
        try:
            with open(os.path.join(self.d, n), encoding="utf-8") as f:
                return f.read()
        except FileNotFoundError:
            return None

    def scrivi(self, n, x, versione=False):
        p = os.path.join(self.d, n); t = p + ".nuovo"
        with os.fdopen(os.open(t, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            f.write(x if isinstance(x, str) else json.dumps(x, ensure_ascii=False, indent=1)); f.flush(); os.fsync(f.fileno())
        if versione and os.path.exists(p):
            shutil.copy2(p, os.path.join(self.d, "versioni", "%s-%03d-%s" % (time.strftime("%Y%m%d-%H%M%S"), time.time() * 1000 % 1000, n)))
        os.replace(t, p)


class App:
    def __init__(self, cartella, codice=None):
        self.a = Archivio(cartella); self.codice = codice or secrets.token_urlsafe(16); self.allinea()

    def vista(self, c=None):
        c = c or self.a.leggi("bozza.json"); t = self.a.leggi("trovati.json"); k = self.a.leggi("collegamento.json"); ok = self.a.leggi("casa_configurata.json")
        return dict(collegamento=dict(url=k["url"]) if k else None, letto=dict(quando=t["quando"], elementi=t["elementi"], apparecchi=len(t["trovati"])) if t else None, config=c,
                    dubbi=casa.dubbi(c) if c else [], carta=casa.carta(c) if c else "", in_uso_coerente=self.coerente(), approvata=ok.get("approvata") if ok else None, uguale=bool(ok and c and ok["config"] == c))

    def collega(self, b):
        k = self.a.leggi("collegamento.json") or {}
        url = str(b.get("url") or k.get("url") or "").strip().rstrip("/"); token = str(b.get("token") or "").strip(); u = urllib.parse.urlsplit(url)
        if u.scheme not in ("http", "https") or not u.hostname or u.username or u.query or u.fragment:
            raise Errore("Scrivi l'indirizzo di Home Assistant, per esempio http://homeassistant.local:8123")
        if not token:
            if url != k.get("url"):             # il token salvato vale solo per il suo indirizzo
                raise Errore("Serve il token di accesso per questo indirizzo.")
            token = k["token"]
        if not token.isascii() or not token.isprintable():
            raise Errore("Il token contiene caratteri non validi.")
        t = leggi_casa(url, token)
        self.a.scrivi("collegamento.json", dict(url=url, token=token)); self.a.scrivi("trovati.json", t)
        c = self.a.leggi("bozza.json")
        c = casa.controlla(casa.aggiorna(c, t["trovati"]) if c else casa.nuova(t["trovati"], t["aree"], t["piani"], t["persone"]))
        self.a.scrivi("bozza.json", c, True)
        return self.vista(c)

    def salva(self, b):
        c = casa.controlla(b.get("config")); t = self.a.leggi("trovati.json")
        c = casa.controlla(casa.aggiorna(c, t["trovati"])) if t else c
        self.a.scrivi("bozza.json", c)
        return self.vista(c)

    def coerente(self):
        """Il Markdown e' la copia del testo approvato, che sta nel JSON insieme alla configurazione."""
        ok = self.a.leggi("casa_configurata.json")
        return not ok or "carta" not in ok or self.a.testo("carta_della_casa.md") == ok["carta"]

    def allinea(self):
        if not self.coerente():                 # interrotto fra le due scritture, o Markdown cambiato a mano
            self.a.scrivi("carta_della_casa.md", self.a.leggi("casa_configurata.json")["carta"], True)

    def approva(self, b):
        v = self.salva(b)
        if len(v["carta"]) > casa.CARTA_MAX:
            raise Errore("La carta è lunga %d caratteri e il massimo è %d: accorcia note e nomi, o segna «Non serve a Euri» qualche apparecchio. La bozza è salvata, la carta in uso resta quella di prima." % (len(v["carta"]), casa.CARTA_MAX))
        self.a.scrivi("casa_configurata.json", dict(approvata=int(time.time()), config=v["config"], carta=v["carta"]), True)      # vale da qui: una scrittura sola
        self.allinea()
        return self.vista(v["config"])


def gestore(app, porta):
    class G(BaseHTTPRequestHandler):
        server_version = "Euri"; sys_version = ""

        def log_message(self, *a):
            pass

        def manda(self, s, x, tipo="application/json"):
            d = x if isinstance(x, bytes) else json.dumps(x, ensure_ascii=False).encode()
            self.send_response(s); self.send_header("Content-Type", tipo + "; charset=utf-8"); self.send_header("Content-Length", str(len(d))); self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"); self.send_header("X-Content-Type-Options", "nosniff"); self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers(); self.wfile.write(d)

        def locale(self):                       # anche contro siti che puntano il proprio nome a questo computer
            p = self.server.server_address[1]
            return self.headers.get("Host") in ("127.0.0.1:%d" % p, "localhost:%d" % p)

        def entra(self):
            return hmac.compare_digest(self.headers.get("X-Codice", "").encode(), app.codice.encode())

        def do_GET(self):
            u = self.path.split("?")[0]
            if not self.locale():
                return self.manda(403, dict(errore="Accesso solo da questo computer."))
            if u in FILE:
                with open(os.path.join(QUI, FILE[u][0]), "rb") as f:
                    return self.manda(200, f.read(), FILE[u][1])
            if u != "/api/stato":
                return self.manda(404, dict(errore="Non trovato."))
            if not self.entra():
                return self.manda(401, dict(errore="Apri la pagina dal collegamento completo mostrato all'avvio."))
            self.manda(200, app.vista())

        def do_POST(self):
            f = {"/api/collega": app.collega, "/api/salva": app.salva, "/api/approva": app.approva}.get(self.path)
            try:
                n = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                n = -1
            if not 0 <= n <= 2_000_000:
                self.close_connection = True
                return self.manda(413, dict(errore="Richiesta troppo grande."))
            d = self.rfile.read(n)
            if not self.locale() or not self.entra():
                return self.manda(401, dict(errore="Apri la pagina dal collegamento completo mostrato all'avvio."))
            if not f:
                return self.manda(404, dict(errore="Non trovato."))
            try:
                b = json.loads(d.decode("utf-8"))
                if not isinstance(b, dict):
                    raise ValueError
                with app.a.blocco:
                    r = f(b)
            except Errore as e:
                return self.manda(400, dict(errore=str(e)))
            except OSError:
                return self.manda(500, dict(errore="Non riesco a scrivere sul disco. Riprova: se non basta, riavvia questo programma."))
            except (ValueError, KeyError, TypeError, AttributeError):
                return self.manda(400, dict(errore="Dati non validi: non ho salvato nulla."))
            self.manda(200, r)
    return ThreadingHTTPServer(("127.0.0.1", porta), G)


def main():
    p = argparse.ArgumentParser(); p.add_argument("cartella"); p.add_argument("--porta", type=int, default=8830); p.add_argument("--ha-url"); p.add_argument("--ha-token-file"); a = p.parse_args()
    app = App(a.cartella)
    if a.ha_url and a.ha_token_file:
        with open(os.path.expanduser(a.ha_token_file)) as f:
            app.collega(dict(url=a.ha_url, token=f.read()))
    s = gestore(app, a.porta); print("Apri: http://localhost:%d/#%s" % (s.server_address[1], app.codice), flush=True)
    try:
        s.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    sys.exit(main())
