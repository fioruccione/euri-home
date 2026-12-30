#!/usr/bin/env python3
"""Voce: stessa chat e stessi permessi, frasi solo per numero, in memoria solo cio' che si e' ascoltato."""
import http.client, io, json, os, tempfile, threading, time, unittest, wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from urllib.parse import urlparse
import euri_service as e, voce
from accessi import Accessi, _sigilla

b = io.BytesIO()
with wave.open(b, "wb") as w: w.setparams((1, 2, 16000, 0, "NONE", "")); w.writeframes(b"\1\0" * 16000)
WAV = b.getvalue()
PROVA = "24" + "68"          # PIN inventato


class Finto(BaseHTTPRequestHandler):
    """Adattatore, casa, riconoscitore e sintesi, tutti insieme."""
    def log_message(self, *a): pass
    def fuori(self, x, tipo="application/json"):
        self.send_response(200); self.send_header("Content-Type", tipo); self.send_header("Content-Length", str(len(x))); self.end_headers(); self.wfile.write(x)
    def do_GET(self): self.fuori(json.dumps({"stato": "soggiorno 20 gradi"} if self.path == "/casa" else {}).encode())
    def do_POST(self):
        c = self.rfile.read(int(self.headers["Content-Length"])); S = self.server
        if self.path == "/testo": return self.fuori(b'{"testo": " Come   va? "}')
        if self.path == "/voce": S.dette.append(json.loads(c)["testo"]); return self.fuori(WAV, "audio/wav")
        if self.path == "/anticipa": S.anticipi.append(json.loads(c)); return self.fuori(b"{}")
        S.chieste.append(json.loads(c)["messages"]); self.send_response(200); self.end_headers()
        try:
            for p in S.pezzi:
                self.wfile.write(b"data: " + json.dumps({"choices": [{"delta": {"content": p}, "finish_reason": None}]}).encode() + b"\n\n"); self.wfile.flush(); time.sleep(S.pausa)
            self.wfile.write(b'data: {"choices": [{"delta": {}, "finish_reason": "stop"}]}\n\ndata: [DONE]\n\n')
        except OSError: pass


class Prova(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory(); f = os.path.join(self.d.name, "p.json")
        with open(f, "w") as x: json.dump({k: {"display": k, "level": l, "pin_hash": _sigilla(PROVA)} for k, l in (("ada", "adult"), ("bea", "adult"), ("ospite", "guest"))}, x)
        self.f = ThreadingHTTPServer(("127.0.0.1", 0), Finto); F = self.f; F.dette, F.anticipi, F.chieste, F.pausa = [], [], [], 0; F.pezzi = ["Tutto bene. ", "In soggiorno ci sono 20.6 gradi. ", "Fuori piove."]
        u = urlparse("http://127.0.0.1:%d" % F.server_port); morto = urlparse("http://127.0.0.1:9")
        self.p = [mock.patch.object(e, "STRATA", u), mock.patch.object(e, "CASA", u), mock.patch.object(e, "MEM", morto), mock.patch.object(e, "ACCESSI", Accessi(f, f + ".s")), mock.patch.object(e, "registra", lambda *a: None), mock.patch.object(e, "salva_scambi", lambda: True),
                  mock.patch.object(voce, "ASCOLTO", u), mock.patch.object(voce, "PAROLA", u), mock.patch("sys.stderr")]
        [x.start() for x in self.p]; e.DA_SALVARE.clear(); self.s = ThreadingHTTPServer(("127.0.0.1", 0), e.H)
        for x in (self.f, self.s): x.daemon_threads = True; threading.Thread(target=x.serve_forever, daemon=True).start()

    def tearDown(self):
        for x in (self.s, self.f): x.shutdown(); x.server_close()
        [x.stop() for x in reversed(self.p)]; e.SESSIONS.clear(); e.DA_SALVARE.clear(); self.d.cleanup()

    def chiama(self, via, corpo=None, t=None, metodo=None, crudo=False):
        c = http.client.HTTPConnection("127.0.0.1", self.s.server_port, timeout=10); d = corpo if isinstance(corpo, bytes) else None if corpo is None else json.dumps(corpo).encode()
        c.request(metodo or ("GET" if corpo is None else "POST"), via, d, {"Authorization": "Bearer " + t} if t else {}); r = c.getresponse(); x = r.read(); c.close()
        return r.status, x if crudo else (json.loads(x) if x[:1] == b"{" else x)

    def entra(self, chi): return self.chiama("/api/login", {"profile": chi, "pin": PROVA})[1]["token"]

    def aspetta(self, vero, secondi=10):
        fine = time.time() + secondi
        while not vero() and time.time() < fine: time.sleep(.02)
        self.assertTrue(vero())

    def parla(self, t, testo="come va?", con_calma=False):
        self.assertEqual(self.chiama("/api/voce/inizio", {}, t)[0], 200)
        if con_calma: self.aspetta(lambda: any(not a["solo_conversazione"] for a in self.f.anticipi))       # chi parla ci mette qualche secondo: la casa si legge intanto
        x = self.chiama("/api/chat", {"message": testo, "voce": True}, t, crudo=True)[1].decode()
        return [json.loads(l[6:]) for l in x.split("\n") if l.startswith("data: ")]

    def storia(self, t): return [m["content"] for m in self.chiama("/api/storia", t=t)[1]["messaggi"]]

    def test_giro_completo(self):
        t = self.entra("ada"); self.assertTrue(self.chiama("/api/storia", t=t)[1]["voce"]); self.assertEqual(self.chiama("/api/voce/testo", WAV, t), (200, {"testo": "Come va?"}))
        ev = self.parla(t); fr = [(x["turno"], x["frase"]) for x in ev if "frase" in x]; self.assertEqual([n for _, n in fr], [0, 1, 2])
        s, a = self.chiama("/api/voce/frase?turno=%s&n=1" % fr[0][0], t=t, crudo=True); self.assertEqual((s, a[:4]), (200, b"RIFF")); self.assertEqual(self.f.dette, ["In soggiorno ci sono 20,6 gradi."])
        self.assertEqual(self.storia(t), []); self.chiama("/api/voce/detto", {"turno": fr[0][0], "frasi": 3}, t); self.assertEqual(self.storia(t), ["come va?", "Tutto bene. In soggiorno ci sono 20.6 gradi. Fuori piove."])

    def test_la_risposta_continua_cio_che_e_stato_letto(self):
        t = self.entra("ada"); self.parla(t, con_calma=True); self.aspetta(lambda: any(a["solo_conversazione"] for a in self.f.anticipi))
        a = next(x["messages"] for x in self.f.anticipi if not x["solo_conversazione"]); r = self.f.chieste[-1]; self.assertEqual(r[:len(a) - 1], a[:-1]); self.assertTrue(r[len(a) - 1]["content"].startswith(a[-1]["content"])); self.assertTrue(any(x["solo_conversazione"] for x in self.f.anticipi))

    def test_regole_lette_aprendo_la_pagina(self):
        for chi, n in (("ospite", 0), ("ada", 1)):
            t = self.entra(chi); self.storia(t); fine = time.time() + (2 if n else .4)
            while len(self.f.anticipi) < 1 and time.time() < fine: time.sleep(.02)
            self.assertEqual(len(self.f.anticipi), n)
        self.parla(t); a = self.f.anticipi[0]; self.assertTrue(a["solo_conversazione"]); self.assertEqual(self.f.chieste[-1][:len(a["messages"])], a["messages"])

    def test_in_memoria_solo_cio_che_si_e_sentito(self):
        t = self.entra("ada"); ev = self.parla(t); self.chiama("/api/voce/detto", {"turno": ev[1]["turno"], "frasi": 1}, t); self.assertEqual(self.storia(t)[1], "Tutto bene." + voce.FERMATA)
        self.chiama("/api/voce/detto", {"turno": ev[1]["turno"], "frasi": 3}, t); self.assertEqual(len(self.storia(t)), 2); self.assertEqual(len(e.DA_SALVARE), 1); self.assertNotIn("piove", json.dumps(e.DA_SALVARE[0][2]))
        self.parla(t, "e poi?"); self.assertTrue(any(m["content"].startswith("Tutto bene. […qui") for m in self.f.chieste[-1]))        # la volta dopo il modello lo rilegge

    def test_interrotta_prima_di_sentire_qualcosa(self):
        t = self.entra("ada"); ev = self.parla(t); self.chiama("/api/voce/detto", {"turno": ev[1]["turno"], "frasi": 0}, t); self.assertTrue(self.storia(t)[1].endswith(e.INTERROTTA))

    def test_fermata_mentre_scrive(self):
        for udite in (1, 0):
            t = self.entra("ada"); self.f.pausa = .3; self.f.pezzi = ["Prima frase. ", "Seconda frase. ", "Terza. ", "Quarta. ", "Quinta."]; w = threading.Thread(target=self.parla, args=(t,)); w.start(); s = e.SESSIONS[t]; fine = time.time() + 4
            while not (s["detta"] and s["detta"].frasi) and time.time() < fine: time.sleep(.01)
            v = s["detta"]; self.chiama("/api/voce/detto", {"turno": v.id, "frasi": udite}, t); self.chiama("/api/chat/stop", {}, t); w.join(5); self.assertLess(len(v.frasi), 5); self.assertEqual(len(self.storia(t)), 2)
            self.assertTrue(self.storia(t)[1].endswith(voce.FERMATA if udite else e.INTERROTTA)); self.assertTrue(self.storia(t)[1].startswith("Prima frase."))

    def test_scrivere_dopo_aver_parlato(self):
        t = self.entra("ada"); self.parla(t); self.chiama("/api/chat", {"message": "scritto"}, t, crudo=True); self.assertIn("Tutto bene. In soggiorno ci sono 20.6 gradi. Fuori piove.", [m["content"] for m in self.f.chieste[-1]]); self.assertEqual(len(self.storia(t)), 4)

    def test_chi_non_puo(self):
        t, o, x = self.entra("ada"), self.entra("ospite"), self.entra("bea"); ev = self.parla(t); via = "/api/voce/frase?turno=%s&n=0" % ev[1]["turno"]
        for k, atteso in ((None, 401), ("falso", 401), (o, 403)):
            for v, c in (("inizio", {}), ("testo", WAV), ("detto", {})): self.assertEqual(self.chiama("/api/voce/" + v, c, k)[0], atteso)
            self.assertEqual(self.chiama(via, t=k)[0], atteso)
        self.assertEqual(self.chiama(via, t=x)[0], 404); self.assertFalse(self.chiama("/api/storia", t=o)[1]["voce"]); self.assertEqual(self.f.dette, [])
        self.assertNotIn(b"frase", self.chiama("/api/chat", {"message": "ciao", "voce": True}, o, crudo=True)[1])        # l'ospite scrive e basta

    def test_frasi_solo_per_numero(self):
        t = self.entra("ada"); i = self.parla(t)[1]["turno"]
        for q in ("turno=%s&n=9" % i, "turno=%s&n=-1" % i, "turno=x&n=0", "turno=%s&n=ciao" % i, "", "turno=%s&n=%%C2%%B2" % i): self.assertEqual(self.chiama("/api/voce/frase?" + q, t=t)[0], 404)

    def test_audio_troppo_lungo_e_programmi_fermi(self):
        t = self.entra("ada"); self.assertEqual(self.chiama("/api/voce/testo", b"x" * 20, t)[0], 413)
        with mock.patch.object(voce, "ASCOLTO", urlparse("http://127.0.0.1:9")): self.assertEqual(self.chiama("/api/voce/testo", WAV, t)[0], 502)

    def test_guida_solo_a_voce(self):
        t = self.entra("ada"); self.parla(t); self.assertTrue(self.f.chieste[-1][-2]["content"].endswith(e.GUIDA_VOCE))
        self.chiama("/api/chat", {"message": "scritto"}, t, crudo=True); self.assertNotIn(e.GUIDA_VOCE, json.dumps(self.f.chieste[-1], ensure_ascii=False))

    def test_spenta(self):
        t = self.entra("ada")
        with mock.patch.object(voce, "ASCOLTO", urlparse("")):
            self.assertFalse(self.chiama("/api/storia", t=t)[1]["voce"]); self.assertEqual(self.chiama("/api/voce/inizio", {}, t)[0], 403); self.assertNotIn(b"frase", self.chiama("/api/chat", {"message": "ciao", "voce": True}, t, crudo=True)[1]); self.assertEqual(len(self.storia(t)), 2); self.assertEqual(self.f.anticipi, [])

    def test_pronuncia_e_frasi(self):
        for a, z in (("Sono 20.6 °C.", "Sono 20,6 gradi."), ("Alle 17:05 e alle 18:00", "Alle 17 e 5 e alle 18 in punto"), ("**610 W** e 5.2 kWh", "610 watt e 5,2 chilowattora"), ("umidità 48%", "umidità 48 per cento"), ("17.0 gradi", "17 gradi"), ("1.250 euro", "1.250 euro"), ("Che bello! 😊", "Che bello!"), ("Ciao ❤️ a tutti 👨‍👩‍👧 👍🏻", "Ciao a tutti"), ("Fuori 5 °C ☀️", "Fuori 5 gradi"), ("Perché è così, città!", "Perché è così, città!")): self.assertEqual(voce.pronuncia(a), z)
        self.assertEqual(voce.frasi("Ciao! Sono 20.6 gradi.\n- cucina\n- bagno\n\n"), ["Ciao!", "Sono 20.6 gradi.", "cucina", "bagno"]); self.assertEqual(voce.frasi("… "), [])


if __name__ == "__main__":
    unittest.main()
