#!/usr/bin/env python3
"""Indicatore di attivita' (stdlib, anche Python 3.8)."""
import json, os, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse
import attivita as a


def posto(i=0, lavora=True, scritti=0, tot=2000, letti=500, cache=500, task=7):
    return {"id": i, "id_task": task, "is_processing": lavora, "n_prompt_tokens": tot, "n_prompt_tokens_processed": letti,
            "n_prompt_tokens_cache": cache, "next_token": [{"n_decoded": scritti}], "prompt": "SEGRETO"}


class T(unittest.TestCase):
    def test_fasi(self):
        r, _ = a.riassumi([posto(lavora=False), posto(1, False)], {}, 1); self.assertEqual((r["fase"], r["lavori"], r["posti"]), ("libero", 0, 2))
        r, _ = a.riassumi([posto(), posto(1, False)], {}, 1); self.assertEqual((r["fase"], r["letto"]), ("legge", 33))
        r, p = a.riassumi([posto(scritti=40), posto(1, letti=1499)], {}, 0); self.assertEqual((r["fase"], r["lavori"], r["letto"]), ("scrive", 2, 99))
        self.assertNotIn("velocita", r)
        r, _ = a.riassumi([posto(scritti=90)], p, 2.0); self.assertEqual(r["velocita"], 25.0)
        r, _ = a.riassumi([posto(scritti=90, task=8)], p, 2.0); self.assertNotIn("velocita", r)      # un altro lavoro: nessun confronto
        self.assertNotIn("SEGRETO", json.dumps(r))

    def test_servizio(self):
        S = {"ready": True, "slots": [posto()], "n": 0}

        class H(BaseHTTPRequestHandler):
            def log_message(self, *x): pass
            def do_GET(self):
                S["n"] += 1; b = json.dumps({"ready": S["ready"]} if self.path == "/health" else S["slots"]).encode()
                self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
        s = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=s.serve_forever, daemon=True).start()
        ora = [100.0]; x = a.Attivita(urlparse("http://127.0.0.1:%d" % s.server_port), orologio=lambda: ora[0])
        self.assertEqual((x.stato()["fase"], x.stato()["state"], S["n"]), ("legge", "occupato", 2))      # la seconda viene dalla memoria
        ora[0] += 2; S["slots"] = []; r = x.stato(); self.assertEqual(r["fase"], "ignoto"); self.assertNotEqual(r["state"], "disponibile")
        ora[0] += 2; S["ready"] = False; self.assertEqual(x.stato()["fase"], "errore")
        ora[0] += 2; s.shutdown(); s.server_close(); self.assertEqual(x.stato()["detail"], "il modello non risponde")

    def test_adattatore_passa_solo_numeri(self):
        import euri_gemma_server as g, euri_lfm_server as base
        S = [posto(scritti=3)]

        class H(BaseHTTPRequestHandler):
            def log_message(self, *x): pass
            def do_GET(self):
                b = json.dumps(S).encode(); self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
        s = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=s.serve_forever, daemon=True).start(); v = base.LLAMA
        try:
            base.LLAMA = urlparse("http://127.0.0.1:%d" % s.server_port); r = g.posti_motore()
            self.assertNotIn("SEGRETO", json.dumps(r)); self.assertEqual(a.riassumi(r, {}, 1)[0]["fase"], "scrive")
            s.shutdown(); s.server_close(); self.assertIsNone(g.posti_motore())
        finally: base.LLAMA = v

    def test_macchina(self):
        with tempfile.TemporaryDirectory() as d:
            for n, tipo, t in ((0, "GPU-therm", "61400"), (1, "PMIC-Die", "99000"), (2, "CPU-therm", "")):
                os.mkdir("%s/z%d" % (d, n)); open("%s/z%d/type" % (d, n), "w").write(tipo); open("%s/z%d/temp" % (d, n), "w").write(t)
            open(d + "/load", "w").write("712\n"); open(d + "/mem", "w").write("MemTotal: 31734492 kB\nMemAvailable: 10481196 kB\n")
            v = a.CARICO_GPU, a.ZONE, a.MEMORIA
            try:
                a.CARICO_GPU, a.ZONE, a.MEMORIA = d + "/load", d + "/z*", d + "/mem"
                self.assertEqual(a.macchina(0), {"gpu": 71, "gradi": 61, "memoria_libera": 10.0, "memoria": 30.3})
                a.CARICO_GPU = a.ZONE = a.MEMORIA = d + "/manca"; self.assertEqual(a.macchina(0), {})
            finally: a.CARICO_GPU, a.ZONE, a.MEMORIA = v


if __name__ == "__main__": unittest.main()
