#!/usr/bin/env python3
"""Servizio HTTP di SOLA LETTURA per la percezione della casa (backend, sul Xavier dove vive il
token). Espone GET /casa -> STATO CASA testuale (con cache breve), GET /oggetti?testo= -> righe dei soli
oggetti nominati (vedi catalogo.py) e GET /health. Non espone il
token ne' alcuna scrittura: usa esclusivamente ha_read (che a sua volta fa solo GET verso HA)."""
import os, sys, json, time, threading
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
import catalogo, ha_read, schede

TTL = float(os.environ.get("CASA_TTL", "15"))
OGGETTI = ha_read.CASA.get("oggetti", [])
SCHEDE = schede.carica(schede.PERCORSO)
_cache = {"t": 0.0, "text": "", "stati": []}
_lock = threading.Lock()

def letto():
    """(testo, stati) della stessa lettura: il riassunto e gli oggetti non si contraddicono."""
    now = time.time()
    with _lock:
        if _cache["text"] and now - _cache["t"] < TTL:
            return _cache["text"], _cache["stati"]
    stati = ha_read.leggi_stati()           # solo letture; il token resta dentro ha_read
    text = ha_read.snapshot_casa(stati)
    with _lock:
        _cache.update(t=now, text=text, stati=stati)
    return text, stati

def oggetti(query):
    q = parse_qs(query)
    testo, prima, chiede = q.get("testo", [""])[0][:2000], tuple(q.get("prima", [])[-3:]), q.get("richiesta", [None])[0]
    r = catalogo.blocco(testo, letto()[1], OGGETTI, prima, richiesta=chiede)
    if SCHEDE and not r.get("elenco"):
        try:
            r.update(schede.blocco(testo, letto()[1], SCHEDE, chiede == "ragionamento", prima, chiede == "ricordo"))
        except Exception as e:                  # una scheda scritta male non toglie le letture
            sys.stderr.write("[ha-svc] schede: %s\n" % type(e).__name__)
    return r

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, code, obj):
        b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if self.path.startswith("/health"):
            return self._send(200, {"ok": True, "ttl": TTL})
        if self.path.startswith("/casa"):
            try:
                return self._send(200, {"stato": letto()[0], "ts": int(time.time())})
            except Exception as e:
                return self._send(502, {"error": str(e)})
        if self.path.startswith("/oggetti"):
            try:
                return self._send(200, oggetti(urlparse(self.path).query))
            except Exception as e:
                return self._send(502, {"error": type(e).__name__})
        self._send(404, {"error": "not found"})

def main():
    host = os.environ.get("CASA_HOST", "127.0.0.1"); port = int(os.environ.get("CASA_PORT", "8899"))
    sys.stderr.write("[ha-svc] percezione casa (SOLA LETTURA) su %s:%d  TTL=%ss\n" % (host, port, TTL))
    sys.stderr.flush()
    ThreadingHTTPServer((host, port), H).serve_forever()

if __name__ == "__main__":
    main()
