"""Profili, PIN e telefoni ricordati, anche passando dal servizio vero (memoria e modello assenti)."""
import http.client, json, os, random, stat, tempfile, threading, unittest

# PIN inventati a ogni giro: niente numeri scritti nel codice
PA, PF, PO, PN, PX = random.sample([str(n) for n in range(2000, 9999) if len(set(str(n))) == 4 and str(n) not in "0123456789" and str(n) not in "9876543210"], 5)

D = tempfile.mkdtemp(); P = os.path.join(D, "profili.json")
with open(P, "w") as f:
    json.dump({"admin": {"pin": PA, "display": "Silvio", "level": "admin"}, "flora": {"pin": PF, "display": "Flora", "level": "adult"},
               "ospite": {"pin": PO, "display": "Ospite", "level": "guest"}}, f)
os.environ.update(EURI_PROFILES=P, EURI_SESSIONI=P + ".sessioni", EURI_MEM_URL="http://127.0.0.1:9", STRATA_URL="http://127.0.0.1:9")
import accessi, euri_service as e
accessi.GIRI = 1000


class Base(unittest.TestCase):
    def setUp(self):
        self.t = [1000.0]; self.d = tempfile.mkdtemp(); self.p = os.path.join(self.d, "p.json")
        with open(self.p, "w") as f:
            json.dump({"admin": {"pin": PA, "display": "Silvio", "level": "admin"}, "flora": {"pin": PF, "display": "Flora", "level": "adult"}}, f)
        self.a = self.apri()

    def apri(self):
        return accessi.Accessi(self.p, self.p + ".sessioni", lambda: self.t[0])

    def no(self, codice, *a):
        with self.assertRaises(accessi.Errore) as c: self.a.gestisci("admin", *a, "tok")
        self.assertEqual(c.exception.codice, codice)

    def test_niente_pin_in_chiaro_e_file_privati(self):
        self.a.ricorda("chiave-segreta", "flora", "iPhone")
        testo = open(self.p).read() + open(self.p + ".sessioni").read()
        for x in (PA, '"pin"', "chiave-segreta"): self.assertNotIn(x, testo)
        for f in (self.p, self.p + ".sessioni"): self.assertEqual(stat.S_IMODE(os.stat(f).st_mode), 0o600)
        self.assertTrue(self.apri().verifica("flora", PF, "x"))

    def test_blocco_tentativi(self):
        for _ in range(5): self.assertIsNone(self.a.verifica("flora", PX, "telefono"))
        with self.assertRaises(accessi.Errore): self.a.verifica("flora", PF, "telefono")
        self.assertTrue(self.a.verifica("flora", PF, "altro"))          # gli altri dispositivi entrano
        self.t[0] += 61; self.assertTrue(self.a.verifica("flora", PF, "telefono"))
        self.assertIsNone(self.a.verifica("nessuno", PF, "z"))

    def test_telefono_ricordato(self):
        self.a.ricorda("k", "flora", "Mozilla iPhone"); self.a = self.apri()
        self.assertEqual(self.a.riprendi("k")[0], "flora"); self.assertIsNone(self.a.riprendi("altra"))
        self.assertEqual(self.a.elenco()[1]["dispositivi"][0]["nome"], "iPhone")
        self.t[0] += 80 * 86400; self.assertTrue(self.a.riprendi("k"))      # usarlo lo rinnova
        self.t[0] += 91 * 86400; self.assertIsNone(self.a.riprendi("k"))

    def test_cambio_pin_e_disattivazione_scollegano(self):
        for azione, dati in (("pin", {"pin": PN}), ("disattiva", {}), ("scollega", {}), ("livello", {"level": "limited"})):
            self.a.gestisci("admin", "riattiva", {"key": "flora"}, "io")
            self.a.ricorda("k", "flora", ""); self.a.ricorda("io", "admin", "")
            self.assertEqual(self.a.gestisci("admin", azione, dict(dati, key="flora"), "io"), "flora")
            self.assertIsNone(self.a.riprendi("k"), azione); self.assertTrue(self.a.riprendi("io"))

    def test_regole(self):
        for pin in ("123", "1234", "8765", "0000", "abcd", "", None, "123456789"): self.no(400, "pin", {"key": "flora", "pin": pin})
        self.no(400, "disattiva", {"key": "admin"}); self.no(400, "livello", {"key": "admin", "level": "guest"})
        self.no(400, "livello", {"key": "flora", "level": "dio"}); self.no(404, "pin", {"key": "x", "pin": PN})
        self.no(400, "nome", {"key": "flora", "display": "silvio"}); self.no(400, "nome", {"key": "flora", "display": "<b>x"}); self.no(400, "boh", {"key": "flora"})

    def test_nuovo_profilo_non_eredita_ricordi(self):
        self.a.gestisci("admin", "disattiva", {"key": "flora"}, "t"); self.a.gestisci("admin", "nome", {"key": "flora", "display": "Vecchia"}, "t")
        self.a.gestisci("admin", "aggiungi", {"display": "Flora", "level": "adult", "pin": PN}, "t")
        self.assertIn("flora2", self.a.profili); self.assertNotIn("flora", [k for k, _ in self.a.attivi()])
        self.a.gestisci("admin", "aggiungi", {"display": "Ricordi", "level": "guest", "pin": PN}, "t"); self.assertNotIn("ricordi", self.a.profili)


class Servizio(unittest.TestCase):
    @classmethod
    def setUpClass(c):
        c.srv = e.ThreadingHTTPServer(("127.0.0.1", 0), e.H); threading.Thread(target=c.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(c): c.srv.shutdown(); c.srv.server_close()

    def api(self, m, p, d=None, t=None):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_port, timeout=10)
        c.request(m, p, json.dumps(d) if d is not None else None, {"Authorization": "Bearer " + t} if t else {})
        r = c.getresponse(); b = r.read(); c.close(); return r.status, json.loads(b)

    def entra(self, k, pin, ricordami=False):
        s, j = self.api("POST", "/api/login", {"profile": k, "pin": pin, "ricordami": ricordami}); self.assertEqual(s, 200, j); return j["token"]

    def test_giro(self):
        a = self.entra("admin", PA, True); f = self.entra("flora", PF, True); o = self.entra("ospite", PO, True)
        self.assertEqual([self.api("GET", "/api/utenti", None, t)[0] for t in (None, f, o, a)], [401, 403, 403, 200])
        self.assertEqual(self.api("POST", "/api/utenti", {"azione": "pin", "key": "admin", "pin": PX, "mio_pin": PF}, f)[0], 403)
        self.assertNotIn("hash", json.dumps(self.api("GET", "/api/utenti", None, a)[1]))
        e.SESSIONS.clear(); e.ACCESSI = e.load_accessi()                     # riavvio
        self.assertEqual([self.api("GET", "/api/me", None, t)[0] for t in (a, f, o)], [200, 200, 401])
        s = e.SESSIONS[f]; self.assertNotIn(f, s["session_id"]); s["history"] += [{"role": "user", "content": "ciao", "t": 1}]
        self.assertEqual(self.api("GET", "/api/storia", None, f)[1]["messaggi"], [{"role": "user", "content": "ciao"}])
        self.assertEqual(self.api("POST", "/api/utenti", {"azione": "pin", "key": "flora", "pin": PN, "mio_pin": PX}, a)[0], 403)
        self.assertEqual(self.api("GET", "/api/me", None, f)[0], 200)
        self.assertEqual(self.api("POST", "/api/utenti", {"azione": "pin", "key": "flora", "pin": PN, "mio_pin": PA}, a)[0], 200)
        self.assertEqual(self.api("GET", "/api/me", None, f)[0], 401)         # scollegata subito
        self.assertEqual(self.api("POST", "/api/login", {"profile": "flora", "pin": PF})[0], 401); self.entra("flora", PN)
        self.api("POST", "/api/logout", {}, a); e.SESSIONS.clear(); self.assertEqual(self.api("GET", "/api/me", None, a)[0], 401)


class Conversazione(unittest.TestCase):
    def test_dopo_ore_conversazione_nuova(self):
        s = e.new_session("flora", {"display": "Flora", "level": "adult"}); a = s["session_id"]; t = s["ultimo"]
        e.remember(s, "ciao", "Ciao Flora!", "stop", t + 60); self.assertEqual((s["session_id"], s["turn_seq"]), (a, 1))
        e.remember(s, "ciao", "Ciao di nuovo!", "stop", t + 8 * 3600); self.assertNotEqual(s["session_id"], a); self.assertEqual(s["turn_seq"], 1)


if __name__ == "__main__":
    unittest.main()
