#!/usr/bin/env python3
"""Adattatore no-think LFM2.5 (llama.cpp) — drop-in al posto dello shim Strata per Euri Home.

Perche': LFM2.5 e' un modello "con ragionamento" il cui chat template FORZA sempre un blocco
<think> lunghissimo, e i flag standard non lo spengono. Qui costruiamo noi il prompt ChatML
terminandolo con un blocco <think></think> GIA' CHIUSO: il modello salta il ragionamento e
risponde diretto (stessa tecnica dello shim Qwen4). In piu' usiamo le penalita' anti-ripetizione
di llama.cpp (assenti in Strata), che erano la causa dei loop.

Espone esattamente cio' che si aspetta euri-web:
  GET  /health  -> {"ready": bool}         (riflette /health di llama-server)
  GET  /slots   -> []                        (euri-web lo avvolge in try/except)
  POST /v1/chat/completions (stream SSE OpenAI)  -> inoltra a llama-server /completion

Reversibile: per tornare a Qwen4 fermare questo + llama-server e riavviare euri-strata.
Nessuna azione sui dispositivi, nessun dato fuori dal Xavier. Solo lettura/conversazione.
"""
import os, sys, json, http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

HOST   = os.environ.get("EURI_LFM_HOST", "127.0.0.1")
PORT   = int(os.environ.get("EURI_LFM_PORT", "8080"))
LLAMA  = urlparse(os.environ.get("LLAMA_URL", "http://127.0.0.1:8081"))
MAXCAP = int(os.environ.get("EURI_LFM_MAXTOK", "1200"))
TEMP   = float(os.environ.get("EURI_LFM_TEMP", "1.0"))
TOP_P  = float(os.environ.get("EURI_LFM_TOP_P", "0.95"))
TOP_K  = int(os.environ.get("EURI_LFM_TOP_K", "40"))
REP_PEN = float(os.environ.get("EURI_LFM_REP_PEN", "1.1"))   # anti-ripetizione (assente in Strata)
REP_LAST = int(os.environ.get("EURI_LFM_REP_LAST", "256"))

IM_START = "<|im_start|>"
IM_END = "<|im_end|>"


def build_prompt(messages):
    """ChatML con blocco <think></think> gia' chiuso -> niente ragionamento, risposta diretta."""
    parts = []
    for m in messages:
        role = m.get("role", "user")
        content = m.get("content", "") or ""
        parts.append("%s%s\n%s%s\n" % (IM_START, role, content, IM_END))
    parts.append("%sassistant\n<think></think>\n" % IM_START)
    return "".join(parts)


def nome_conversazione(d):
    """Un nome qualsiasi che distingue una conversazione dalle altre, se chi chiama lo manda."""
    x = d.get("conversazione")
    return x[:64] if isinstance(x, str) and x else None


def prepara(prompt, chi=None):
    """Aggiunte alla richiesta decise dal modello usato (Gemma: quale posto). Va chiusa con ``rilascia``."""
    return {}


def rilascia(aggiunte):
    pass


class Filtro:
    """Ferma la risposta quando il modello ricomincia da capo: con un </think> spurio (il blocco e'
    gia' chiuso nel prompt) o ripetendo il proprio inizio. Il testo che POTREBBE essere una
    ripetizione viene trattenuto finche' non e' chiaro, cosi' il doppione non arriva a schermo."""
    INIZIO = 40            # caratteri iniziali che, se ricompaiono, segnano la ripetizione
    MARCA = "</think>"

    def __init__(self):
        self.tutto = ""    # testo completo ricevuto
        self.fuori = 0     # caratteri gia' emessi
        self.finito = False

    def _sospetto(self):
        """Indice da cui trattenere il testo in coda."""
        t = self.tutto
        n = len(t)
        for k in range(min(len(self.MARCA) - 1, n), 0, -1):
            if t.endswith(self.MARCA[:k]):
                n = len(t) - k
                break
        if len(t) > 2 * self.INIZIO:
            inizio = t[:self.INIZIO]
            for k in range(self.INIZIO - 1, 0, -1):
                if t.endswith(inizio[:k]):
                    n = min(n, len(t) - k)
                    break
        while n > self.fuori and t[n - 1] in "> \n":
            n -= 1
        return n

    def dai(self, delta):
        if self.finito:
            return ""
        self.tutto += delta
        if not self.fuori:
            self.tutto = self.tutto.lstrip()
        i = self.tutto.find(self.MARCA)
        if i >= 0:
            if self.tutto[:i].strip():
                return self._chiudi(i)
            self.tutto = self.tutto[i + len(self.MARCA):].lstrip()
        if len(self.tutto) >= 2 * self.INIZIO:
            i = self.tutto.find(self.tutto[:self.INIZIO], self.INIZIO)
            if i >= 0:
                return self._chiudi(i)
        return self._emetti(self._sospetto())

    def _chiudi(self, fine):
        self.finito = True
        return self._emetti(len(self.tutto[:fine].rstrip("> \n")))

    def _emetti(self, fine):
        out = self.tutto[self.fuori:fine] if fine > self.fuori else ""
        self.fuori = max(self.fuori, fine)
        return out

    def resto(self):
        return "" if self.finito else self._emetti(len(self.tutto))


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        b = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        try: self.wfile.write(b)
        except OSError: pass

    def do_GET(self):
        p = urlparse(self.path).path
        if p == "/health":
            ok = False
            try:
                c = http.client.HTTPConnection(LLAMA.hostname, LLAMA.port or 80, timeout=4)
                c.request("GET", "/health"); r = c.getresponse(); ok = (r.status == 200)
                r.read(); c.close()
            except Exception:
                ok = False
            return self._json(200, {"ready": bool(ok)})
        if p == "/slots":
            return self._json(200, [])
        return self._json(404, {"error": "not found"})

    def do_POST(self):
        if urlparse(self.path).path == "/v1/chat/completions":
            return self._chat()
        return self._json(404, {"error": "not found"})

    def _read_json(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def _chat(self):
        d = self._read_json()
        messages = d.get("messages") or []
        try:
            maxtok = min(int(d.get("max_tokens") or MAXCAP), MAXCAP)
        except (TypeError, ValueError):
            maxtok = MAXCAP
        # il chiamante puo' solo ABBASSARE la temperatura (turni che riportano dati misurati)
        try:
            temp = max(0.0, min(float(d.get("temperature", TEMP)), TEMP))
        except (TypeError, ValueError):
            temp = TEMP
        req = {
            "prompt": build_prompt(messages), "n_predict": maxtok,
            "temperature": temp, "top_p": TOP_P, "top_k": TOP_K,
            "repeat_penalty": REP_PEN, "repeat_last_n": REP_LAST,
            "stream": True, "cache_prompt": True, "stop": [IM_END, IM_START],
        }
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        up = None
        acc = 0
        aggiunte = {}
        try:
            aggiunte = prepara(req["prompt"], nome_conversazione(d))
            req.update(aggiunte)
            up = http.client.HTTPConnection(LLAMA.hostname, LLAMA.port or 80, timeout=600)
            up.request("POST", "/completion", body=json.dumps(req).encode("utf-8"),
                       headers={"Content-Type": "application/json"})
            resp = up.getresponse()
            finish = "error"                 # se il modello cade a meta', la risposta non e' conclusa
            filtro = Filtro()
            while True:
                line = resp.readline()
                if not line:
                    break
                line = line.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                try:
                    o = json.loads(line[5:].strip())
                except ValueError:
                    continue
                delta = filtro.dai(o.get("content", ""))
                if o.get("stop"):
                    delta += filtro.resto()
                if delta:
                    acc += len(delta)
                    chunk = {"choices": [{"delta": {"content": delta}, "finish_reason": None}]}
                    # write puo' lanciare OSError se il client (euri-web) ha chiuso -> STOP
                    self.wfile.write(b"data: " + json.dumps(chunk).encode("utf-8") + b"\n\n")
                    self.wfile.flush()
                if filtro.finito:
                    finish = "stop"
                    break
                if o.get("stop"):
                    limite = o.get("stopped_limit") or o.get("stop_type") == "limit"
                    finish = "length" if limite else "stop"
                    break
            end = {"choices": [{"delta": {}, "finish_reason": finish}]}
            self.wfile.write(b"data: " + json.dumps(end).encode("utf-8") + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            sys.stderr.write("[euri-lfm] chat: %d char, finish=%s\n" % (acc, finish)); sys.stderr.flush()
        except OSError:
            # euri-web ha chiuso (STOP) o upstream caduto: chiudo l'upstream -> llama-server interrompe
            sys.stderr.write("[euri-lfm] connessione chiusa (STOP/caduta) dopo %d char\n" % acc); sys.stderr.flush()
        finally:
            rilascia(aggiunte)
            try:
                if up: up.close()
            except Exception:
                pass


def main():
    sys.stderr.write("[euri-lfm] adattatore no-think LFM2.5 su %s:%d -> %s (temp=%.2f rep_pen=%.2f)\n"
                     % (HOST, PORT, LLAMA.geturl(), TEMP, REP_PEN))
    sys.stderr.flush()
    ThreadingHTTPServer((HOST, PORT), H).serve_forever()


if __name__ == "__main__":
    main()
