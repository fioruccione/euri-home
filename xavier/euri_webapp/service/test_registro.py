"""Registro dei percorsi e domanda si'/no: niente testi nel registro, niente posti rubati, niente blocchi se fallisce."""
import http.client, http.server, io, json, threading, unittest
from contextlib import redirect_stderr
from urllib.parse import urlparse

import euri_gemma_server as g
import euri_lfm_server as base
import euri_service as e


class Registro(unittest.TestCase):
    def riga(self, s, reg):
        f = io.StringIO()
        with redirect_stderr(f): e.registra(s, 100.0, reg)
        return f.getvalue()

    def test_una_riga_con_il_turno(self):
        s = {"session_id": "abc", "turn_seq": 3, "level": "admin", "profile": "x", "ultimo": 100.0}
        r = self.riga(s, {"via": "diario", "regola": "accaduto", "fatti": 10})
        d = json.loads(r.split("[euri-percorso] ")[1]); self.assertEqual(r.count("\n"), 1)
        self.assertEqual((d["turno"], d["via"], d["regola"], d["fatti"]), ("abc:2", "diario", "accaduto", 10))

    def test_scambio_non_salvato_o_ospite_senza_turno(self):
        s = {"session_id": "abc", "turn_seq": 3, "level": "admin", "profile": "x", "ultimo": 50.0}
        self.assertIsNone(json.loads(self.riga(s, {}).split("] ", 1)[1])["turno"])
        self.assertIsNone(json.loads(self.riga(dict(s, level="guest", ultimo=100.0), {}).split("] ", 1)[1])["turno"])

    def test_un_errore_non_tocca_la_conversazione(self):
        self.assertIn("registro: KeyError", self.riga({}, {}))


class Intento(unittest.TestCase):
    def setUp(self):
        self.viste = viste = []; self.risposta = "SI"; io_ = self

        class L(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                viste.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                b = json.dumps({"choices": [{"message": {"content": io_.risposta}}]}).encode()
                self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
        self.srv = http.server.HTTPServer(("127.0.0.1", 0), L); threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.prima = base.LLAMA; base.LLAMA = urlparse("http://127.0.0.1:%d" % self.srv.server_port); g.POSTI = g.Posti(2)

    def tearDown(self):
        base.LLAMA = self.prima; self.srv.shutdown(); self.srv.server_close()

    def test_usa_il_posto_meno_recente_e_lo_libera(self):
        i = g.POSTI.prendi("conversazione in corso"); g.POSTI.lascia(i)
        self.assertEqual(g.intento("fammi il punto"), "SI")
        self.assertEqual((self.viste[0]["id_slot"], self.viste[0]["temperature"]), (1 - i, 0)); self.assertFalse(g.POSTI.occupati)
        self.assertEqual(g.POSTI.testi[i], "conversazione in corso")

    def test_dal_servizio_vero_e_il_resto_passa_al_gestore_di_prima(self):
        # /intento appartiene a Gemma. Altri test ripristinano il gestore LFM in base.H.
        s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), g.H)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        def f(m, u, b=None):
            c = http.client.HTTPConnection("127.0.0.1", s.server_port, timeout=5); c.request(m, u, b); r = c.getresponse(); return r.status, json.loads(r.read())
        try:
            self.assertEqual(f("GET", "/intento?testo=com%27%C3%A8"), (200, {"intento": "SI"}))
            self.assertIn("com'è", self.viste[0]["messages"][1]["content"])
            self.assertEqual(f("POST", "/altro", "{}")[0], 404); self.assertEqual(f("GET", "/altro")[0], 404)
        finally:
            s.shutdown(); s.server_close()

    def test_tutti_occupati_non_aspetta(self):
        g.POSTI.prendi("a"); g.POSTI.prendi("b"); self.assertIsNone(g.intento("x")); self.assertEqual(self.viste, [])

    def test_risposta_strana_o_modello_spento(self):
        self.risposta = "FORSE"; self.assertIsNone(g.intento("x"))
        base.LLAMA = urlparse("http://127.0.0.1:9"); self.assertIsNone(g.intento("x")); self.assertFalse(g.POSTI.occupati)


if __name__ == "__main__":
    unittest.main()
