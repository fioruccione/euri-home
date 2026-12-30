#!/usr/bin/env python3
"""Configurazione dentro Euri: solo l'amministratore, PIN per cio' che cambia Euri, carta usata subito dopo l'approvazione."""
import http.client, json, os, tempfile, threading, unittest
from http.server import ThreadingHTTPServer
from unittest import mock
import euri_service as e
from accessi import Accessi, _sigilla
from configura import casa, servizio

PROVA = "24" + "68"          # PIN inventato
LETTO = dict(trovati=casa.raggruppa([dict(e="light.x", d="d1", dn="Luce cucina", a=None, c=None, h=False, n=None)]), aree=["Cucina"], piani=[], persone=["Flora"], quando=1, elementi=1)


class Prova(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory(); f = os.path.join(self.d.name, "p.json"); self.c = os.path.join(self.d.name, "casa")
        with open(f, "w") as x: json.dump({k: {"display": k, "level": l, "pin_hash": _sigilla(PROVA)} for k, l in (("silvio", "admin"), ("flora", "adult"), ("ospite", "guest"))}, x)
        self.p = [mock.patch.object(e, "ACCESSI", Accessi(f, f + ".s")), mock.patch.object(e, "CONFIGURA", self.c), mock.patch.object(servizio, "leggi_casa", lambda u, t: LETTO), mock.patch.dict(os.environ, EURI_CARTA=os.path.join(self.c, "carta_della_casa.md")), mock.patch("sys.stderr")]
        [x.start() for x in self.p]; self.s = ThreadingHTTPServer(("127.0.0.1", 0), e.H); self.s.daemon_threads = True; threading.Thread(target=self.s.serve_forever, daemon=True).start()

    def tearDown(self): self.s.shutdown(); self.s.server_close(); [x.stop() for x in reversed(self.p)]; e.SESSIONS.clear(); e._CONFIGURA.clear(); self.d.cleanup()

    def chiama(self, via, corpo=None, t=None):
        c = http.client.HTTPConnection("127.0.0.1", self.s.server_port, timeout=10); c.request("GET" if corpo is None else "POST", via, None if corpo is None else json.dumps(corpo), {"Authorization": "Bearer " + t} if t else {}); r = c.getresponse(); x = r.read(); c.close()
        return r.status, json.loads(x) if x[:1] == b"{" else x

    def entra(self, chi): return self.chiama("/api/login", {"profile": chi, "pin": PROVA})[1]["token"]

    def test_solo_amministratore(self):
        for t, atteso in ((None, 401), (self.entra("flora"), 403), (self.entra("ospite"), 403)):
            self.assertEqual(self.chiama("/configura/api/stato", t=t)[0], atteso)
            for v in ("collega", "salva", "approva"): self.assertEqual(self.chiama("/configura/api/" + v, {"mio_pin": PROVA}, t)[0], atteso)
        self.assertFalse(os.path.exists(self.c)); self.assertFalse(self.chiama("/api/storia", t=self.entra("flora"))[1]["configura"]); self.assertTrue(self.chiama("/api/storia", t=self.entra("silvio"))[1]["configura"])

    def test_giro(self):
        t = self.entra("silvio"); self.assertIsNone(self.chiama("/configura/api/stato", t=t)[1]["config"])
        self.assertEqual(self.chiama("/configura/api/collega", {"url": "http://ha", "token": "x", "mio_pin": PROVA}, t)[0], 400)      # token solo su https
        e.configura_casa().a.scrivi("collegamento.json", dict(url="http://ha", token="segreto")); self.assertEqual(self.chiama("/configura/api/collega", {"mio_pin": "0"}, t)[0], 403)
        s, v = self.chiama("/configura/api/collega", {"mio_pin": PROVA}, t); self.assertEqual(s, 200); self.assertNotIn("segreto", json.dumps(v)); c = v["config"]; c["note"] = ["Il cancello resta chiuso."]
        self.assertEqual(self.chiama("/configura/api/salva", {"config": c}, t)[0], 200); self.assertIsNone(e.carta_casa("adult"))
        self.assertEqual(self.chiama("/configura/api/approva", {"config": c}, t)[0], 403); self.assertIsNone(e.carta_casa("adult"))
        s, v = self.chiama("/configura/api/approva", {"config": c, "mio_pin": PROVA}, t); self.assertTrue(s == 200 and v["uguale"]); self.assertIn("cancello", e.carta_casa("adult")); self.assertIsNone(e.carta_casa("guest"))
        self.assertEqual(self.chiama("/configura/api/salva", {"config": 3}, t)[0], 400)

    def test_pagina(self):
        for v in ("/configura", "/configura/", "/configura/pagina.js", "/configura/pagina.css"): self.assertIn(self.chiama(v)[0], (200, 302))
        for v in ("/configura/servizio.py", "/configura/../p.json", "/configura/api/altro"): self.assertIn(self.chiama(v)[0], (401, 404))
        with mock.patch.object(e, "CONFIGURA", None): self.assertEqual(self.chiama("/configura/")[0], 404)


if __name__ == "__main__":
    unittest.main()
