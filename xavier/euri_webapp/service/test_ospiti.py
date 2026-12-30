#!/usr/bin/env python3
"""Ospiti: Euri chiacchiera, ma di casa, storico e ricordi non riceve nulla e non chiede nulla. La famiglia resta come prima."""
import http.client, json, os, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from urllib.parse import urlparse
import euri_service as e
from accessi import Accessi, _sigilla

PROVA = "24" + "68"          # PIN inventato
SEGNI = ("SEGNO-CASA", "SEGNO-RICORDO", "SEGNO-STORICO", "SEGNO-OGGETTO", "SEGNO-CARTA")
RICORDO = {"fatti": [{"id": "f1", "fatto": "SEGNO-RICORDO", "citazione": "SEGNO-RICORDO", "quando": 1, "chi": "ada"}], "verbatim": []}
SERIE = {"blocco": "SEGNO-STORICO", "metrica": "consumi", "anche_adesso": True, "commento": True}


class Modello(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        self.server.chieste.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))).get("messages")); self.send_response(200); self.end_headers()
        self.wfile.write(b'data: {"choices": [{"delta": {"content": "Ciao."}, "finish_reason": "stop"}]}\n\ndata: [DONE]\n\n')


class Ospiti(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory(); f, carta = (os.path.join(self.d.name, x) for x in ("p.json", "carta.md"))
        with open(f, "w") as x: json.dump({k: {"display": k, "level": l, "pin_hash": _sigilla(PROVA)} for k, l in (("ada", "adult"), ("ugo", "limited"), ("capo", "admin"), ("visita", "guest"), ("strano", "altro"))}, x)
        with open(carta, "w") as x: x.write("# Carta\nSEGNO-CARTA")
        self.m = ThreadingHTTPServer(("127.0.0.1", 0), Modello); self.m.chieste = []; self.usi = []
        def spia(nome, x): return mock.patch.object(e, nome, lambda *a, **k: (self.usi.append(nome), x)[1])
        self.p = [mock.patch.object(e, "ACCESSI", Accessi(f, f + ".s")), mock.patch.object(e, "STRATA", urlparse("http://127.0.0.1:%d" % self.m.server_port)), mock.patch.object(e, "MEM", urlparse("http://127.0.0.1:9")), mock.patch.object(e, "salva_scambi", lambda: True),
                  mock.patch.dict(os.environ, EURI_CARTA=carta), mock.patch("sys.stderr"), spia("fetch_casa", "SEGNO-CASA"), spia("mem_get_recall", RICORDO), spia("mem_get_serie", SERIE), spia("fetch_oggetti", {"blocco": "SEGNO-OGGETTO", "oggetti": ["x"], "blocco_schede": "SEGNO-OGGETTO"})]
        [x.start() for x in self.p]; e.DA_SALVARE.clear(); self.s = ThreadingHTTPServer(("127.0.0.1", 0), e.H)
        for x in (self.m, self.s): x.daemon_threads = True; threading.Thread(target=x.serve_forever, daemon=True).start()

    def tearDown(self):
        for x in (self.s, self.m): x.shutdown(); x.server_close()
        [x.stop() for x in reversed(self.p)]; e.SESSIONS.clear(); e.DA_SALVARE.clear(); self.d.cleanup()

    def posta(self, via, corpo, t=None):
        c = http.client.HTTPConnection("127.0.0.1", self.s.server_port, timeout=10); c.request("POST", via, json.dumps(corpo), {"Authorization": "Bearer " + t} if t else {}); r = c.getresponse(); x = r.read().decode(); c.close(); return r.status, x

    def chiede(self, chi, *domande):
        t = json.loads(self.posta("/api/login", {"profile": chi, "pin": PROVA})[1])["token"]; self.usi.clear(); self.m.chieste.clear()
        for d in domande: self.assertIn("Ciao.", self.posta("/api/chat", {"message": d, "voce": True}, t)[1])
        return json.dumps(self.m.chieste, ensure_ascii=False)

    def test_ospite_e_livello_sconosciuto_non_ricevono_nulla(self):
        for chi in ("visita", "strano"):
            x = self.chiede(chi, "Chi c'è in casa adesso?", "Quanti gradi ci sono in cucina?", "Quanto abbiamo consumato ieri?", "Ti ricordi cosa ho detto?", "Quali sensori puoi leggere?")
            self.assertEqual([k for k in SEGNI if k in x], [], chi); self.assertEqual(self.usi, [], chi); self.assertIn("riservati alla famiglia", x)

    def test_famiglia_come_prima(self):
        for chi in ("ada", "ugo", "capo"):
            x = self.chiede(chi, "Com'è adesso la cucina?"); self.assertNotIn("riservati alla famiglia", x); self.assertEqual(set(self.usi), {"fetch_casa", "mem_get_recall", "mem_get_serie", "fetch_oggetti"}); self.assertIn("SEGNO-CASA", x); self.assertIn("SEGNO-CARTA", x)

    def test_lettura_anticipata_mai_per_ospiti(self):
        e.anticipa_casa({"level": "guest"}); self.assertEqual(self.usi, []); self.assertEqual(self.m.chieste, [])


if __name__ == "__main__":
    unittest.main()
