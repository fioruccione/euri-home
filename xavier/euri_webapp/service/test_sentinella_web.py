"""La sentinella nella pagina e nella chat: chi la vede, chi la accende, e che cosa Euri puo' dire quando e' accesa o spenta."""
import http.client, http.server, json, threading, time, unittest
from datetime import datetime
from unittest import mock
from urllib.parse import urlparse

import euri_service as e
from promesse import ONESTA_SPENTA, Filtro

ACCESA = {"attiva": True, "chi": "Ada", "fino_ora": "2:00", "collegata": True, "sensori": ["giardino", "garage"], "scatti": [{"nome": "giardino", "ore": ["21:05"]}], "nota": []}


class Pagina(unittest.TestCase):
    def setUp(self):
        self.viste = viste = []
        class S(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def fai(self):
                n = int(self.headers.get("Content-Length") or 0); viste.append((self.path, json.loads(self.rfile.read(n) or b"{}")))
                b = json.dumps(ACCESA).encode(); self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
            do_GET = do_POST = fai
        self.finta = http.server.HTTPServer(("127.0.0.1", 0), S); self.vera = e.ThreadingHTTPServer(("127.0.0.1", 0), e.H)
        for s in (self.finta, self.vera): threading.Thread(target=s.serve_forever, daemon=True).start()
        self.livello = "admin"
        for p in (mock.patch.object(e, "SENTINELLA", urlparse("http://127.0.0.1:%d" % self.finta.server_port)),
                  mock.patch.object(e, "get_session", lambda h: self.livello and {"level": self.livello, "display": "Ada", "profile": "ada"})):
            p.start(); self.addCleanup(p.stop)

    def tearDown(self):
        for s in (self.finta, self.vera): s.shutdown(); s.server_close()

    def c(self, d=None):
        h = http.client.HTTPConnection("127.0.0.1", self.vera.server_port, timeout=5); h.request("POST" if d else "GET", "/api/sentinella", d and json.dumps(d)); r = h.getresponse(); return r.status, json.loads(r.read())

    def test_chi_vede_e_chi_accende(self):
        for livello, vede, puo in (("admin", 200, 200), ("adult", 200, 200), ("limited", 200, 403), ("guest", 403, 403), ("strano", 403, 403), (None, 401, 401)):
            self.livello = livello; self.assertEqual((self.c()[0], self.c({"azione": "accendi", "fino": "02:00"})[0], self.c({"azione": "spegni"})[0]), (vede, puo, puo), livello)
        self.livello = "limited"; self.assertFalse(self.c()[1]["puo"])

    def test_chi_lo_decide_la_sessione_e_l_ora_e_la_prossima(self):
        self.c({"azione": "accendi", "fino": "02:00", "chi": "Altri"}); v, d = self.viste[-1]; self.assertEqual((v, d["chi"]), ("/accendi", "Ada")); self.assertTrue(0 < d["fino"] - time.time() <= 86400)
        t = datetime(2027, 1, 1, 21).timestamp(); self.assertEqual(datetime.fromtimestamp(e.prossima("02:00", t)), datetime(2027, 1, 2, 2)); self.assertEqual(datetime.fromtimestamp(e.prossima("23:30", t)), datetime(2027, 1, 1, 23, 30))
        for x in ("", None, "25:00", "ieri", 5): self.assertEqual(self.c({"azione": "accendi", "fino": x})[0], 400, x)
        self.assertEqual(self.c({"azione": "altro"})[0], 400)

    def test_assente_o_ferma(self):
        with mock.patch.object(e, "SENTINELLA", urlparse("http://127.0.0.1:9")): self.assertEqual(self.c()[0], 503)
        with mock.patch.object(e, "SENTINELLA", urlparse("")): self.assertEqual(self.c()[0], 404); self.assertEqual(e.sentinella(), (0, {}))

    def test_movimenti_solo_amministratore(self):
        def c(q=""):
            h = http.client.HTTPConnection("127.0.0.1", self.vera.server_port, timeout=5); h.request("GET", "/api/movimenti" + q); return h.getresponse().status
        for livello, atteso in (("admin", 200), ("adult", 403), ("limited", 403), ("guest", 403), ("strano", 403), (None, 401)):
            self.livello = livello; self.viste.clear(); self.assertEqual(c("?giorni=30"), atteso, livello); self.assertEqual([x[0] for x in self.viste], ["/movimenti?giorni=30"] if atteso == 200 else [], livello)
        self.livello = "admin"; self.assertEqual((c(), c("?giorni=8"), c("?giorni=7&x=1")), (200, 400, 400))
        with mock.patch.object(e, "SENTINELLA", urlparse("http://127.0.0.1:9")): self.assertEqual(c(), 503)
        with mock.patch.object(e, "SENTINELLA", urlparse("")): self.assertEqual(c(), 404)


class Chat(unittest.TestCase):
    def fondo(self, v, **k): return e.componi_messaggi([], "tutto bene?", None, None, {}, guardia=e.blocco_sentinella(v), **k)[-2]["content"]

    def test_euri_sa_se_e_di_guardia(self):
        t = self.fondo(ACCESA); self.assertIn("SENTINELLA ACCESA da Ada, fino alle 2:00", t); self.assertIn("giardino alle 21:05", t); self.assertNotIn("ATTENZIONE", t)
        self.assertIn("non stai controllando", self.fondo(dict(ACCESA, collegata=False))); self.assertNotIn("SENTINELLA", self.fondo({"attiva": False})); self.assertNotIn("SENTINELLA", self.fondo(ACCESA, ospite=True))

    def test_la_battuta_e_vera_solo_da_accesa(self):
        def passa(f, t): return f.dai(t) + f.chiudi()
        t = "Mi metto in modalità sentinella."; self.assertEqual(passa(Filtro(ONESTA_SPENTA), t), t + "\n\n" + ONESTA_SPENTA); self.assertEqual(passa(Filtro("x", True), t), t)
        self.assertEqual(passa(Filtro("È accesa.", True), "Certo, tengo d'occhio tutto io!"), "Certo, tengo d'occhio tutto io!\n\nÈ accesa.")


if __name__ == "__main__":
    unittest.main()
