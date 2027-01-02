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

    def test_conversazione_appena_aperta_resta_nello_stesso_posto(self):
        """Si apre la pagina, si parla, Euri risponde: le regole e la casa si leggono una volta sola."""
        R = [M("system", "REGOLE")]; g.anticipa(R, solo_conversazione=True); self.assertEqual(len(self.viste), 1)
        g.anticipa(R + [ORA]); self.assertEqual(len(self.viste), 2); r = g.prepara(T(R + [ORA, M("user", "ciao")])); g.rilascia(r); self.assertEqual(len(self.viste), 2)
        g.anticipa(R + [M("user", "ciao"), M("assistant", "Ciao!")], solo_conversazione=True); self.assertEqual({i for i, _ in self.viste}, {r["id_slot"]})

    def test_due_conversazioni_appena_aperte_non_si_disturbano(self):
        R = [M("system", "REGOLE")]; ORB = M("system", "PIU TARDI e CASA")
        for _ in "AB": g.anticipa(R, solo_conversazione=True)
        g.anticipa(R + [ORA]); g.anticipa(R + [ORB]); n = len(self.viste)
        r = [g.prepara(T(R + [o, M("user", "x")])) for o in (ORA, ORB)]; self.assertEqual(len(self.viste), n); self.assertNotEqual(r[0]["id_slot"], r[1]["id_slot"]); [g.rilascia(x) for x in r]

    def test_due_letture_di_fila_poi_la_domanda(self):
        """Finita la lettura dopo la risposta parte quella della casa: la domanda aspetta anche quella, e non occupa il posto di un altro."""
        alt = g.prepara(T(B + [ORA, M("user", "x")])); self.lento["s"] = .3; prendi = g.POSTI.prendi
        w = [threading.Thread(target=g.anticipa, args=(A,), kwargs={"solo_conversazione": True}), threading.Thread(target=g.anticipa, args=(A + [ORA],))]
        def lenta(*a, **k):                     # la lettura della casa arriva prima della domanda
            if k.get("testo"): time.sleep(.1)
            return prendi(*a, **k)
        g.POSTI.prendi = lenta; w[0].start(); time.sleep(.1); w[1].start(); r = g.prepara(T(A + [ORA, M("user", "x")])); [x.join() for x in w]
        self.assertIn("id_slot", r); self.assertNotEqual(r["id_slot"], alt["id_slot"]); self.assertEqual(len(self.viste), 3); g.rilascia(r); g.rilascia(alt)

    def test_domanda_gia_partita_la_lettura_rinuncia(self):
        for conv in (A, [M("system", "REGOLE")]):
            r = g.prepara(T(conv + [ORA, M("user", "x")])); self.viste.clear(); self.assertFalse(g.anticipa(conv + [ORA])["letto"]); self.assertEqual(self.viste, [])
            self.assertTrue(g.anticipa(B + [ORA])["letto"]); g.rilascia(r); self.assertTrue(g.anticipa(conv + [ORA])["letto"]); self.assertFalse(g.POSTI.risposte)     # chi parla d'altro legge, e dopo si torna a leggere

    def test_lettura_bloccata_una_sola_scadenza(self):
        """Letture che non finiscono mai: la domanda aspetta al massimo ATTESA in tutto, non una volta per lettura e per giro."""
        vecchia = getattr(g, "ATTESA", None); g.ATTESA = .6
        try:
            for quante in (1, 2):
                g.POSTI = g.Posti(2)
                for i in range(quante): a = g.Anticipo(T(A)[:-len("<|turn>model\n")]); g.POSTI.anticipi[i] = a; g.POSTI.occupati.add(i)
                t = time.monotonic(); r = g.prepara(T(A + [ORA, M("user", "x")])); self.assertLess(time.monotonic() - t, 1.2); self.assertEqual(r.get("id_slot"), 1 if quante == 1 else None); g.rilascia(r)
        finally: g.ATTESA = vecchia

    def test_due_appena_aperte_letture_sovrapposte(self):
        """Stesse regole, case lette in momenti diversi: nessuna delle due ferma la lettura dell'altra e nessuna rilegge."""
        R = [M("system", "REGOLE")]; ORB = M("system", "PIU TARDI e CASA"); esiti = {}
        for c in "ab": g.anticipa(R, solo_conversazione=True, chi=c)
        self.viste.clear(); self.lento["s"] = .4; leggi = lambda c, o: esiti.update({c: g.anticipa(R + [o], chi=c)["letto"]})
        w = [threading.Thread(target=leggi, args=x) for x in (("a", ORA), ("b", ORB))]; w[0].start(); time.sleep(.1); w[1].start(); time.sleep(.1); r = {}
        q = [threading.Thread(target=lambda c=c, o=o: r.update({c: g.prepara(T(R + [o, M("user", "x")]), c)})) for c, o in (("a", ORA), ("b", ORB))]; [x.start() for x in q]; [x.join() for x in w + q]
        self.assertEqual(esiti, {"a": True, "b": True}); self.assertEqual(self.chiusi, []); self.assertNotEqual(r["a"]["id_slot"], r["b"]["id_slot"])
        self.assertEqual(sum(p.endswith("CASA") for _, p in self.viste), 2); [g.rilascia(x) for x in r.values()]; self.assertFalse(g.POSTI.occupati or g.POSTI.anticipi)

    def test_analisi_ferma_la_propria_lettura_non_quella_di_un_altro(self):
        """Un'analisi dei consumi parte dalle sole regole: la lettura della sua conversazione non serve piu', quella di un altro si'."""
        self.lento["s"] = 5; esiti = {}; w = [threading.Thread(target=lambda c=c, x=x: esiti.update({c: g.anticipa(x + [ORA], chi=c)["letto"]})) for c, x in (("a", A), ("b", B))]; [x.start() for x in w]; time.sleep(.3); self.lento["s"] = 0
        r = g.prepara(T([M("system", "REGOLE"), M("system", "DATI"), M("user", "ieri?")]), "a"); time.sleep(.1); self.assertEqual(len(self.chiusi), 1); self.assertIn("a1", self.chiusi[0]); g.rilascia(r); [x.join(8) for x in w]; self.assertFalse(esiti["a"])

    def test_chi_comincia_non_cancella_la_conversazione_di_un_altro(self):
        a = g.prepara(T(A + [ORA, M("user", "x")])); g.rilascia(a); g.anticipa(A, solo_conversazione=True); b = g.prepara(T([M("system", "REGOLE"), ORA, M("user", "nuovo")])); self.assertNotEqual(a["id_slot"], b["id_slot"]); g.rilascia(b)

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

    def test_dopo_la_risposta_si_legge_la_conversazione_della_domanda_dopo(self):
        """A ogni lunghezza, anche quando si tolgono i messaggi vecchi: stesso inizio, o si rilegge tutto."""
        visti = []; vecchio = e._anticipa; e._anticipa = lambda m, solo=False, chi=None: visti.append(m); s = {"history": [], "togli": set(), "level": "adult", "stopped": False}
        try:
            for i in range(40):
                v = e.voce.Turno(lambda *x: None); v.scambio = ("domanda %d" % i, "risposta %d" % i, "stop", 1e9 + i, True); e.anticipa_conversazione(s, v)
                s["history"] += [dict(M("user", v.scambio[0]), t=v.scambio[3]), dict(M("assistant", v.scambio[1]), t=v.scambio[3])]; e.accorcia(s["history"])
                self.assertEqual([m["content"] for m in visti[-1]], [m["content"] for m in e.componi_messaggi(s["history"], "x", None, None, None, carta=e.carta_casa("adult"))[:-2]], i)
        finally: e._anticipa = vecchio

    def test_storico_negato_si_toglie_anche_dalla_lettura(self):
        cap = {"consumi": ["consumo elettrico"]}; no = "Non ho dati storici sui consumi, non posso vedere lo storico."
        h = [x for i in range(3) for x in (dict(M("user", "u%d" % i), t=1e9 - 50 + i), dict(M("assistant", no if i == 1 else "va bene"), t=1e9 - 50 + i))]
        self.assertEqual(len(e.storia_attuale(h, cap)), 4)
        a = e.messaggi_in_anticipo(h, self.CASA, 1e9, carta="C", capacita=cap); m = e.componi_messaggi(h, "x", self.CASA, None, {"capacita": cap}, 1e9, carta="C", anticipata=True)
        self.assertTrue(T(m).startswith(T(a)[:-len("<turn|>\n<|turn>model\n")]))
        visti = []; vecchio = e._anticipa; e._anticipa = lambda m, solo=False, chi=None: visti.append(m)
        try: e.anticipa_conversazione({"history": h, "togli": set(), "level": "adult", "stopped": False, "capacita": cap})
        finally: e._anticipa = vecchio
        self.assertEqual(len([x for x in visti[0] if x["role"] != "system"]), 4)

    def test_storico_resta_com_era(self):
        s = {"blocco": "DATI", "metrica": "consumi"}; f = lambda x: e.componi_messaggi([], "quanto ieri?", self.CASA, None, s, 1e9, carta="C", anticipata=x)
        self.assertEqual(f(True), f(False))

    def test_spenta_non_cambia_nulla(self):
        m = e.componi_messaggi([], "ciao", self.CASA, None, None, 1e9); self.assertIn("STATO CASA (sola lettura, aggiornato ora, da Home Assistant; valori di ADESSO, non dicono com'era stanotte o prima):\nsoggiorno", m[-2]["content"])


if __name__ == "__main__":
    unittest.main()
