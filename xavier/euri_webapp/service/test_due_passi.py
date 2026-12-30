#!/usr/bin/env python3
"""Lettura in due passi per Gemma: il primo e' un vero inizio del secondo, e se fallisce non blocca."""
import json, threading, unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse
import euri_lfm_server as base
prima = base.build_prompt, base.IM_END, base.IM_START, base.prepara, base.rilascia
import euri_gemma_server as g
base.build_prompt, base.IM_END, base.IM_START, base.prepara, base.rilascia = prima          # gli altri test usano la versione LFM

P = "<|turn>system\nREGOLE<turn|>\n<|turn>user\nu1<turn|>\n<|turn>model\na1<turn|>\n"
Q = P + "<|turn>system\nORA<turn|>\n<|turn>user\nu2<turn|>\n<|turn>model\n"


class DuePassi(unittest.TestCase):
    def setUp(self):
        self.viste = viste = []

        class S(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                d = json.loads(self.rfile.read(int(self.headers["Content-Length"]))); viste.append((self.path, d))
                b = json.dumps({"prompt": Q}).encode()
                self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
        self.s = HTTPServer(("127.0.0.1", 0), S); threading.Thread(target=self.s.serve_forever, daemon=True).start()
        self.vecchi = base.LLAMA, g.DUE_PASSI
        base.LLAMA = urlparse("http://127.0.0.1:%d" % self.s.server_port)

    def tearDown(self):
        base.LLAMA, g.DUE_PASSI = self.vecchi; self.s.shutdown(); self.s.server_close()

    def test_parte_stabile(self):
        self.assertEqual(g.parte_stabile(Q), P)
        self.assertIsNone(g.parte_stabile("<|turn>system\nREGOLE<turn|>\n<|turn>user\nciao<turn|>\n"))
        self.assertIsNone(g.parte_stabile("<|turn>user\nciao<turn|>\n"))

    def test_spento_non_chiede_nulla(self):
        g.DUE_PASSI = False
        self.assertEqual(g.prepara(Q), {}); self.assertEqual(self.viste, [])

    def test_acceso(self):
        g.DUE_PASSI = True
        r = g.prepara(g.build_prompt([]))
        d = self.viste[1][1]
        self.assertEqual((self.viste[1][0], d["prompt"], d["n_predict"], d["id_slot"]), ("/completion", P, 0, r["id_slot"]))
        self.assertIn(r["id_slot"], g.POSTI.occupati); g.rilascia(r); self.assertFalse(g.POSTI.occupati)

    def test_se_fallisce_si_va_avanti(self):
        g.DUE_PASSI = True; base.LLAMA = urlparse("http://127.0.0.1:9")
        r = g.prepara(Q); g.rilascia(r); self.assertIn("id_slot", r); self.assertFalse(g.POSTI.occupati)

    def test_due_conversazioni_due_posti(self):
        R = "<|turn>system\nREGOLE<turn|>\n"; p = g.Posti(2); c = {"A": R, "B": R}; visti = {"A": set(), "B": set()}
        for i in range(4):
            for k in "AB":
                c[k] += "<|turn>user\n%s%d<turn|>\n" % (k, i); j = p.prendi(c[k]); p.lascia(j); visti[k].add(j)
        self.assertEqual(sorted(map(sorted, visti.values())), [[0], [1]])
        a = p.prendi(c["A"]); b = p.prendi(c["A"])
        self.assertNotEqual(a, b); self.assertIsNone(p.prendi(c["B"]))      # mai in coda dietro a un altro


if __name__ == "__main__":
    unittest.main()
