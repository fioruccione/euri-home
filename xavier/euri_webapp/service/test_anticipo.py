#!/usr/bin/env python3
"""Lettura anticipata: e' davvero l'inizio della richiesta, non ruba posti, si aspetta o si ferma quando serve."""
import json, socket, threading, time, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse
import euri_lfm_server as base
prima = base.build_prompt, base.IM_END, base.IM_START, base.prepara, base.rilascia, base.H
import euri_gemma_server as g
base.build_prompt, base.IM_END, base.IM_START, base.prepara, base.rilascia, base.H = prima
import euri_service as e

M = lambda r, t: {"role": r, "content": t}
A = [M("system", "REGOLE"), M("user", "a1"), M("assistant", "b1")]; B = [M("system", "REGOLE"), M("user", "altra persona"), M("assistant", "ok")]
ORA = M("system", "ORA e CASA"); T = lambda ms: "".join("<|turn>%s\n%s<turn|>\n" % (m["role"], m["content"]) for m in ms) + "<|turn>model\n"


class Motore(unittest.TestCase):
    def setUp(self):
        self.viste = viste = []; self.lento = lento = {"s": 0}; self.chiusi = chiusi = []

        class S(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                d = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/apply-template":
                    b = json.dumps({"prompt": T(d["messages"])}).encode()
                else:
                    viste.append((d["id_slot"], d["prompt"])); fine = time.time() + lento["s"]; self.connection.settimeout(.02)
                    while time.time() < fine:
                        try:
                            if self.connection.recv(1) == b"": chiusi.append(d["prompt"]); return
                        except socket.timeout: pass
                    b = b"{}"
                self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
        self.s = ThreadingHTTPServer(("127.0.0.1", 0), S); threading.Thread(target=self.s.serve_forever, daemon=True).start()
        self.vecchi = base.LLAMA, g.DUE_PASSI, g.POSTI; self.fine = base.IM_END; base.IM_END = "<turn|>"; base.LLAMA = urlparse("http://127.0.0.1:%d" % self.s.server_port); g.DUE_PASSI = True; g.POSTI = g.Posti(2)

    def tearDown(self):
        base.LLAMA, g.DUE_PASSI, g.POSTI = self.vecchi; base.IM_END = self.fine; self.s.shutdown(); self.s.server_close()

    def test_la_domanda_non_fa_rileggere(self):
        self.assertTrue(g.anticipa(A + [ORA])["letto"]); self.assertEqual(len(self.viste), 2); self.viste.clear()
        p = T(A + [ORA, M("user", "domanda")]); r = g.prepara(p); self.assertEqual(self.viste, []); g.rilascia(r)
        self.viste.clear(); g.rilascia(g.prepara(p)); self.assertEqual(len(self.viste), 1)       # dopo la risposta si riparte da capo

    def test_dopo_la_risposta_poi_mentre_parla(self):
        g.anticipa(A, solo_conversazione=True); self.assertEqual([p for _, p in self.viste], [T(A)[:-len("<|turn>model\n")]]); self.viste.clear()
        g.anticipa(A + [ORA]); self.assertEqual(len(self.viste), 1); self.assertTrue(self.viste[0][1].endswith("ORA e CASA"))

    def test_richiesta_vera_composta_da_euri(self):
        """Dalla composizione del servizio al motore: dopo l'anticipo la domanda non deve far rileggere niente."""
        h = [dict(M("user", "ciao"), t=1e9 - 60), dict(M("assistant", "Ciao!"), t=1e9 - 59)]; casa = "soggiorno 20.6 gradi"
        ric = {"fatti": [], "verbatim": [{"chi": "utente", "stato": "evidenza", "provenienza": "conversazione", "quando": "", "quando_ts": 1e9 - 9e5, "testo": "mi piace il mare"}], "chiede_ricordo": False}
        for r_, o in ((None, None), (ric, None), (None, "lampada accesa")):
            self.assertTrue(g.anticipa(e.messaggi_in_anticipo(h, casa, 1e9, carta="C"))["letto"]); self.viste.clear()
            r = g.prepara(T(e.componi_messaggi(h, "come va?", casa, r_, None, 1e9, o, carta="C", anticipata=True))); g.rilascia(r); self.assertEqual(self.viste, [])

    def test_casa_cambiata_rilegge(self):
        g.anticipa(A + [ORA]); self.viste.clear(); r = g.prepara(T(A + [M("system", "ALTRA CASA"), M("user", "x")])); self.assertEqual(len(self.viste), 1); g.rilascia(r)

    def test_domanda_a_meta_lettura_aspetta(self):
        self.lento["s"] = .3; w = threading.Thread(target=g.anticipa, args=(A + [ORA],)); w.start(); time.sleep(.1); r = g.prepara(T(A + [ORA, M("user", "x")])); w.join()
        self.assertEqual(len(self.viste), 2); self.assertEqual({s for s, _ in self.viste}, {r["id_slot"]}); self.assertEqual(self.chiusi, []); g.rilascia(r); self.assertFalse(g.POSTI.occupati or g.POSTI.anticipi)

    def test_lettura_superata_si_ferma(self):
        self.lento["s"] = 5; esito = []; w = threading.Thread(target=lambda: esito.append(g.anticipa(A + [ORA]))); w.start(); time.sleep(.2); t = time.time(); self.lento["s"] = 0
        r = g.prepara(T(A + [M("system", "ALTRA"), M("user", "x")])); w.join(2); self.assertLess(time.time() - t, 1.5); self.assertFalse(esito[0]["letto"]); self.assertIn("id_slot", r); g.rilascia(r); time.sleep(.1); self.assertEqual(len(self.chiusi), 1)

    def test_non_toglie_il_posto_a_chi_riceve_una_risposta(self):
        r = [g.prepara(T(x + [ORA, M("user", "x")])) for x in (A, B)]; self.assertEqual(g.anticipa([M("system", "REGOLE"), M("user", "terzo"), ORA])["motivo"], "posti occupati"); [g.rilascia(x) for x in r]

    def test_chi_scrive_passa_davanti(self):
        r = g.prepara(T(B + [ORA, M("user", "x")])); self.lento["s"] = 5; w = threading.Thread(target=g.anticipa, args=(A + [ORA],)); w.start(); time.sleep(.2); self.lento["s"] = 0; t = time.time()
        q = g.prepara(T([M("system", "REGOLE"), M("user", "terzo"), M("assistant", "k"), ORA, M("user", "x")])); self.assertLess(time.time() - t, 1.5); self.assertIn("id_slot", q); w.join(2); g.rilascia(r); g.rilascia(q); self.assertFalse(g.POSTI.occupati or g.POSTI.anticipi)

    def test_due_persone_posti_diversi(self):
        self.lento["s"] = .2; w = [threading.Thread(target=g.anticipa, args=(x + [ORA],)) for x in (A, B)]; [x.start() for x in w]; [x.join() for x in w]; r = [g.prepara(T(x + [ORA, M("user", "x")])) for x in (A, B)]
        self.assertEqual(len(self.viste), 4); self.assertNotEqual(r[0]["id_slot"], r[1]["id_slot"]); [g.rilascia(x) for x in r]

    def test_motore_spento_o_funzione_spenta(self):
        base.LLAMA = urlparse("http://127.0.0.1:9"); self.assertRaises(OSError, g.anticipa, A + [ORA]); self.assertFalse(g.POSTI.occupati); g.DUE_PASSI = False; self.assertFalse(g.anticipa(A + [ORA])["letto"])


class Messaggi(unittest.TestCase):
    CASA = "soggiorno 20.6 gradi\nfinestra chiusa"
    def comune(self, h, msg, ricordi=None, serie=None, oggetti=None, **k):
        a = e.messaggi_in_anticipo(h, self.CASA, 1e9, carta="C"); m = e.componi_messaggi(h, msg, self.CASA, ricordi, serie, 1e9, oggetti, carta="C", anticipata=True, **k)
        return T(m).startswith(T(a)[:-len("<turn|>\n<|turn>model\n")]), m

    def test_e_l_inizio_della_richiesta(self):
        h = [dict(M("user", "domani torno"), t=1e9 - 90000), dict(M("assistant", "Va bene."), t=1e9 - 89990)]
        ric = {"fatti": [], "verbatim": [{"chi": "utente", "stato": "evidenza", "provenienza": "conversazione", "quando": "", "quando_ts": 1e9 - 9e5, "testo": "mi piace il mare"}], "chiede_ricordo": False}
        for st in ([], h):
            for k in ({}, {"oggetti": "lampada accesa"}, {"ricordi": ric}):
                ok, m = self.comune(st, "com'e' il mare?", **k); self.assertTrue(ok, k); self.assertEqual("".join(x["content"] for x in m).count("STATO CASA (sola"), 1)

    def test_storico_resta_com_era(self):
        s = {"blocco": "DATI", "metrica": "consumi"}; f = lambda x: e.componi_messaggi([], "quanto ieri?", self.CASA, None, s, 1e9, carta="C", anticipata=x)
        self.assertEqual(f(True), f(False))

    def test_spenta_non_cambia_nulla(self):
        m = e.componi_messaggi([], "ciao", self.CASA, None, None, 1e9); self.assertIn("STATO CASA (sola lettura, aggiornato ora, da Home Assistant; valori di ADESSO, non dicono com'era stanotte o prima):\nsoggiorno", m[-2]["content"])


if __name__ == "__main__":
    unittest.main()
