"""Un test per ogni difetto del servizio web trovato dall'audit del 26 dicembre 2026."""
import http.client, json, socket, threading, time, types, unittest
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlparse

import test_accessi as ta
from test_accessi import e, accessi


def pezzo(testo=None, fine=None): return {"choices": [{"delta": {"content": testo} if testo else {}, "finish_reason": fine}]}


class Modello(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        self.server.chiesto.append(json.loads(self.rfile.read(int(self.headers["Content-Length"])))); self.send_response(200); self.end_headers()
        for x in self.server.eventi: self.wfile.write(b"data: " + (x if isinstance(x, bytes) else json.dumps(x).encode()) + b"\n\n")


class Finto(unittest.TestCase):
    def setUp(self):
        self.salvati = []; self.su = True; self.capsula = {"turni": []}
        self.veri = (e.mem_post_scambio, e.mem_get_capsule, e.ACCESSI)
        e.mem_post_scambio = lambda a, sid, t: (self.salvati.append((a, sid, t)) or True) if self.su else self.giu
        self.giu = False; e.DA_SALVARE.clear()
        e.mem_get_capsule = lambda a, timeout=None: self.capsula
        e.SESSIONS.clear(); e.ACCESSI = e.load_accessi()

    def tearDown(self):
        e.mem_post_scambio, e.mem_get_capsule, e.ACCESSI = self.veri; e.SESSIONS.clear(); e.DA_SALVARE.clear()

    def chat(self, s, msg, eventi=None, cade=lambda o: False):
        """Una chat vera, con il modello sostituito da un server che manda ``eventi`` e poi chiude."""
        srv = e.ThreadingHTTPServer(("127.0.0.1", 0), Modello); srv.eventi = eventi or []; srv.chiesto = []
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        h = object.__new__(e.H); h.headers = {"Authorization": "Bearer " + s["token"]}; h._read_json = lambda: {"message": msg}; inviati = []
        def sse(o):
            if cade(o): raise ConnectionResetError()
            inviati.append(o)
        h._sse_open = lambda: None; h._sse = sse
        veri = e.fetch_casa, e.mem_get_serie, e.mem_get_recall, e.STRATA
        e.fetch_casa = lambda timeout=3: ""; e.mem_get_serie = lambda t, timeout=None, prima=(): None; e.mem_get_recall = lambda a, q, timeout=None: None
        e.STRATA = urlparse("http://127.0.0.1:%d" % srv.server_port)
        try: h._chat()
        finally: e.fetch_casa, e.mem_get_serie, e.mem_get_recall, e.STRATA = veri; srv.shutdown(); srv.server_close()
        return inviati, srv.chiesto

    def con(self, t): return e.get_session(types.SimpleNamespace(headers={"Authorization": "Bearer " + t}))
    def flora(self, **k): return e.new_session("flora", {"display": "Flora", "level": "adult"}, **k)


class Sessioni(Finto):
    def test_ospite_non_lascia_e_non_trova_niente(self):
        self.capsula = {"turni": [{"role": "user", "text": "segreto di un altro ospite", "quando": 1, "turn_ref": "x"}]}
        o = e.new_session("ospite", {"display": "Ospite", "level": "guest"}); self.assertEqual(o["history"], [])
        e.remember(o, "sono allergico alle noci", "Capito.", "stop"); self.assertEqual(self.salvati, []); self.assertEqual(len(o["history"]), 2)
        self.assertEqual(len(self.flora()["history"]), 1)                     # chi ha un profilo suo riprende il filo

    def test_ospite_non_cerca_ricordi(self):
        visti = []; vero = e.mem_get_recall, e.fetch_casa, e.mem_get_serie
        e.mem_get_recall = lambda a, q, timeout=None: visti.append(a); e.fetch_casa = lambda timeout=3: ""; e.mem_get_serie = lambda t, timeout=None, prima=(): None
        try:
            for s in (e.new_session("ospite", {"level": "guest"}), self.flora()):
                h = object.__new__(e.H); h.headers = {"Authorization": "Bearer " + s["token"]}; h._read_json = lambda: {"message": "ti ricordi?"}
                h._sse_open = lambda: None; h._sse = lambda o: None; h._chat()
        finally: e.mem_get_recall, e.fetch_casa, e.mem_get_serie = vero
        self.assertEqual(visti, ["flora"])

    def test_scade_davvero(self):
        s = self.flora(); self.assertTrue(self.con(s["token"])); s["visto"] = time.time() - 25 * 3600
        self.assertIsNone(self.con(s["token"])); self.assertNotIn(s["token"], e.SESSIONS)
        r = self.flora(); e.ACCESSI.ricorda(r["token"], "flora", "iPhone"); r["visto"] -= 25 * 3600
        n = self.con(r["token"]); self.assertTrue(n); self.assertIsNot(n, r)   # ricordato: riprende da disco

    def test_revoca_mentre_riprende(self):
        s = self.flora(); t = s["token"]; e.ACCESSI.ricorda(t, "flora", ""); e.SESSIONS.clear()
        def lenta(a, timeout=None): e.ACCESSI.gestisci("admin", "scollega", {"key": "flora"}, "io"); e.chiudi_sessioni("flora"); return self.capsula
        e.mem_get_capsule = lenta
        self.assertIsNone(self.con(t)); e.mem_get_capsule = lambda a, timeout=None: self.capsula; self.assertIsNone(self.con(t))

    def test_revoca_mentre_entra(self):
        ep = e.ACCESSI.epoca("flora"); e.ACCESSI.gestisci("admin", "scollega", {"key": "flora"}, "io")
        s = self.flora(epoca=ep); self.assertFalse(e.ACCESSI.ricorda(s["token"], "flora", "", ep)); self.assertIsNone(self.con(s["token"]))

    def test_scollegato_mentre_si_controlla_il_pin(self):
        """Passa dal login vero: l'epoca va letta prima del PIN, non dopo."""
        e.ACCESSI.gestisci("admin", "pin", {"key": "flora", "pin": ta.PF}, "io"); vera = e.ACCESSI.verifica
        def lenta(*a): r = vera(*a); e.ACCESSI.gestisci("admin", "scollega", {"key": "flora"}, "io"); return r
        e.ACCESSI.verifica = lenta; h = object.__new__(e.H); h.headers = {}; h.client_address = ("test", 1); fuori = []
        h._read_json = lambda: {"profile": "flora", "pin": ta.PF, "ricordami": True}; h._json = lambda c, o: fuori.append((c, o)); h._login()
        self.assertEqual((fuori[0][0], fuori[0][1]["ricordato"]), (200, False)); self.assertIsNone(self.con(fuori[0][1]["token"]))

    def test_amministratore_revocato_a_meta_modifica(self):
        a = e.ACCESSI; a.gestisci("admin", "aggiungi", {"display": "Renata", "level": "admin", "pin": ta.PX}, "t")
        try:
            ep = a.epoca("renata"); a.gestisci("admin", "scollega", {"key": "renata"}, "t")
            for prepara, epoca in ((lambda: None, ep), (lambda: a.gestisci("admin", "livello", {"key": "renata", "level": "adult"}, "t"), None),
                                   (lambda: a.gestisci("admin", "disattiva", {"key": "renata"}, "t"), None)):
                prepara(); prima = json.dumps(a.profili)
                with self.assertRaises(accessi.Errore) as c: a.gestisci("renata", "nome", {"key": "flora", "display": "Altra"}, "t", epoca)
                self.assertEqual((c.exception.codice, json.dumps(a.profili)), (403, prima))
        finally:
            a.profili.pop("renata"); a._salva(a.profili)

    def test_telefono_usato_di_continuo_resta_ricordato(self):
        s = self.flora(); e.ACCESSI.ricorda(s["token"], "flora", ""); visti = []; e.ACCESSI.riprendi = visti.append
        s["visto"] = time.time() - 60; self.con(s["token"]); self.assertEqual(visti, [])
        s["segnato"] -= 3700; self.con(s["token"]); self.con(s["token"]); self.assertEqual(visti, [s["token"]])

    def test_blocco_rilasciato_se_cade_la_linea(self):
        s = self.flora(); h = object.__new__(e.H); h.headers = {"Authorization": "Bearer " + s["token"]}; h._read_json = lambda: {"message": "ciao"}
        def cade(*a): raise ConnectionResetError()
        h._sse_open = h._sse = cade; h._chat(); self.assertFalse(s["lock"].locked())


class Memoria(Finto):
    def test_interrotta_segnata_e_non_ripescata(self):
        s = self.flora(); e.remember(s, "faceva freddo?", "No, la temperatura è stata", "cancel")
        testo = self.salvati[0][2][1]["text"]; self.assertTrue(testo.endswith(e.INTERROTTA)); self.assertIn("interrotta", s["history"][-1]["content"])
        rec = {"verbatim": [{"testo": testo, "chi": "Euri", "stato": "deduzione", "quando_ts": 1}]}; self.assertIsNone(e.costruisci_blocco_ricordi(rec, []))
        e.remember(s, "e poi?", "Tutto bene.", "length"); self.assertNotIn("interrotta", s["history"][-1]["content"])

    def test_frammento_visibile_ma_non_nel_contesto(self):
        s = self.flora(); e.remember(s, "quanto ho consumato?", "Hai consumato 15 kWh e", "cancel")
        _, chiesto = self.chat(s, "e rispetto a ieri com'è andata?", [pezzo("Non lo so."), pezzo(fine="stop"), b"[DONE]"])
        m = chiesto[0]["messages"]; testo = json.dumps(m, ensure_ascii=False); self.assertNotIn("15 kWh", testo); self.assertIn("quanto ho consumato", testo)
        ruoli = [x["role"] for x in m if x["role"] != "system"]; self.assertEqual(ruoli, ["user", "assistant", "user"])
        self.assertIn("15 kWh", s["history"][1]["content"])                   # sullo schermo resta

    def test_frammento_ripreso_dalla_capsula(self):
        self.capsula = {"turni": [{"role": "user", "text": "quanto?", "quando": 1, "turn_ref": "x:0:u"}, {"role": "assistant", "text": "Sono 15 kWh" + e.INTERROTTA, "quando": 2, "turn_ref": "x:0:a"}]}
        self.assertNotIn("15 kWh", json.dumps(e.componi_messaggi(self.flora()["history"], "e ieri?", "", None, None), ensure_ascii=False))

    def test_flusso_finito_senza_conclusione(self):
        for eventi, intera in (([pezzo("Oggi è bello.")], False), ([pezzo("Oggi è bello."), b"[DONE]"], True), ([pezzo("Oggi è bello."), pezzo(fine="stop")], True)):
            s = self.flora(); inviati, _ = self.chat(s, "raccontami qualcosa", eventi)
            self.assertEqual(s["history"][-1]["content"].endswith(e.INTERROTTA), not intera); self.assertEqual(inviati[-1]["finish"], "stop" if intera else "error")

    def test_consegna_finale_fallita_un_solo_scambio(self):
        for msg, cade in (("raccontami qualcosa", lambda o: "done" in o), ("che ore sono?", lambda o: "done" in o), ("che ore sono?", lambda o: True)):
            s = self.flora(); self.salvati.clear(); self.chat(s, msg, [pezzo("Ecco una storia."), pezzo(fine="stop"), b"[DONE]"], cade)
            self.assertEqual((len(self.salvati), len(s["history"])), (1, 2)); self.assertNotIn("interrotta", self.salvati[0][2][1]["text"])

    def test_caduta_a_meta_un_solo_scambio_segnato(self):
        s = self.flora(); n = []; self.chat(s, "raccontami", [pezzo("Prima frase. "), pezzo("Seconda frase. "), pezzo("Terza frase. ")], lambda o: n.append(1) or len(n) > 1)
        self.assertEqual(len(self.salvati), 1); self.assertTrue(self.salvati[0][2][1]["text"].endswith(e.INTERROTTA)); self.assertFalse(s["lock"].locked())

    def primi(self): return [t[2][0]["text"] for t in self.salvati]

    def test_memoria_giu_poi_su(self):
        s = self.flora(); self.su = False; e.remember(s, "uno", "Uno.", "stop"); self.assertEqual(self.salvati, [])
        self.su = True; e.remember(s, "due", "Due.", "stop"); self.assertEqual(self.primi(), ["uno", "due"]); self.assertFalse(e.DA_SALVARE)
        self.assertLess(self.salvati[0][2][0]["quando"], self.salvati[0][2][1]["quando"])

    def test_troppi_in_attesa_restano_gli_ultimi(self):
        s = self.flora(); self.su = False
        for i in range(e.IN_ATTESA + 10): e.remember(s, "m%d" % i, "Va bene.", "stop")
        self.su = True; e.salva_scambi(); self.assertEqual(self.primi(), ["m%d" % i for i in range(10, e.IN_ATTESA + 10)])

    def test_uscire_non_perde_gli_scambi_in_attesa(self):
        for esci in ("logout", "revoca", "scadenza"):
            self.salvati.clear(); s = self.flora(); self.su = False; e.remember(s, esci, "Va bene.", "stop")
            if esci == "logout":
                h = object.__new__(e.H); h.headers = {"Authorization": "Bearer " + s["token"]}; h._json = lambda *a: None; h._logout()
            elif esci == "revoca": e.chiudi_sessioni(e.ACCESSI.gestisci("admin", "scollega", {"key": "flora"}, "io"))
            else: s["visto"] -= 25 * 3600; self.con(s["token"])
            self.assertNotIn(s["token"], e.SESSIONS); self.su = True
            threading.Thread(target=e.riprova_sempre, args=(0.01,), daemon=True).start()     # nessun altro messaggio
            for _ in range(200):
                if self.salvati: break
                time.sleep(0.01)
            self.assertEqual(self.primi(), [esci])

    def test_scambio_rifiutato_non_blocca_gli_altri(self):
        s = self.flora(); self.su, self.giu = False, None; e.remember(s, "impossibile", "Va bene.", "stop"); self.assertFalse(e.DA_SALVARE)

    def test_rifiutati_fuori_dalla_conversazione_aperta(self):
        h = [{"role": "user", "content": "sta in cantina", "ref": "a"}, {"role": "assistant", "content": "In cantina.", "ref": "b"}, {"role": "user", "content": "ho fame"}, {"role": "assistant", "content": "Mangia!"}]
        self.assertEqual([x["content"] for x in e.senza_superati(h, {"a"})], ["ho fame", "Mangia!"]); self.assertEqual(e.senza_superati(h, set()), h)


class Richieste(unittest.TestCase):
    @classmethod
    def setUpClass(c): c.srv = e.ThreadingHTTPServer(("127.0.0.1", 0), e.H); threading.Thread(target=c.srv.serve_forever, daemon=True).start()
    @classmethod
    def tearDownClass(c): c.srv.shutdown(); c.srv.server_close()

    def test_troppo_lunghe_o_sbagliate(self):
        for testa, corpo, atteso in (("9999999999", b"", 413), ("-5", b"", 400), ("abc", b"", 400), ("4", b"ciao", 400), ("2", b"[]", 400)):
            c = socket.create_connection(("127.0.0.1", self.srv.server_port), 5)
            c.sendall(b"POST /api/login HTTP/1.1\r\nHost: x\r\nContent-Length: " + testa.encode() + b"\r\n\r\n" + corpo)
            self.assertEqual(int(c.recv(200).split()[1]), atteso, testa); c.close()

    def test_collegamento_fermo_scade(self):
        self.assertTrue(0 < e.H.timeout <= 120); vero = e.H.timeout; e.H.timeout = 0.3
        try:
            for inizio in (b"", b"GET /api/me HT", b"POST /api/login HTTP/1.1\r\nHost: x\r\nContent-Length: 50\r\n\r\n{"):
                c = socket.create_connection(("127.0.0.1", self.srv.server_port), 5); c.sendall(inizio); t = time.time()
                while c.recv(500): pass                                       # il servizio chiude lui
                self.assertLess(time.time() - t, 3); c.close()
        finally: e.H.timeout = vero

    def test_cambio_del_proprio_pin_resta_collegato(self):
        e.ACCESSI = e.load_accessi(); api = lambda *a: ta.Servizio.api(self, *a)
        k = next(k for k, v in e.ACCESSI.profili.items() if v["level"] == "admin"); _, j = api("POST", "/api/login", {"profile": k, "pin": ta.PA}); altro = api("POST", "/api/login", {"profile": k, "pin": ta.PA})[1]["token"]
        self.assertEqual(api("POST", "/api/utenti", {"azione": "pin", "key": k, "pin": ta.PX, "mio_pin": ta.PA}, j["token"])[0], 200)
        self.assertEqual([api("GET", "/api/me", None, t)[0] for t in (j["token"], altro)], [200, 401])
        self.assertEqual(api("POST", "/api/utenti", {"azione": "pin", "key": k, "pin": ta.PA, "mio_pin": ta.PX}, j["token"])[0], 200)


if __name__ == "__main__":
    unittest.main()
