import copy, json, os, unittest
from datetime import datetime, timedelta, timezone

import disponibilita, fatti, schede_it
import schede as s
import verifica_schede as v

S = s.carica(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "config", "schede.esempio.json"))
STATI = [{"entity_id": "automation.anti_distacco_contatore", "state": "on", "attributes": {"friendly_name": "Anti-distacco contatore"}}]


class Schede(unittest.TestCase):
    def test_esempio_valido_e_errori_detti(self):
        self.assertEqual((len(S), s.controlla(S)), (1, []))
        x = copy.deepcopy(S); x[0]["funzione"][0].update(origine="sentito dire", verificato="ieri"); x[0]["relazioni"][0]["tipo"] = "boh"
        self.assertEqual(len(s.controlla(x + x)), 7)
        self.assertEqual(s.carica("/non/esiste"), [])

    def test_ragionamento_scheda_intera(self):
        b = s.blocco("e se intervenisse l'anti-distacco con la lavatrice accesa?", STATI, S, True)
        t = b["blocco_schede"]
        for x in ("diversa dal salvavita", "Comando inviato:", "Stato letto:", "Legame, agisce su lavastoviglie", "causa non dimostrata: sere fredde",
                  "[ricavato dalle misure, 12/01/2026]", "verificato il 10/01/2026", "Non noto:", "Storico:", "Nessun legame con lavatrice"):
            self.assertIn(x, t)
        self.assertEqual(b["senza_scheda"], []); self.assertTrue(t.startswith("- Sulla domanda: Anti-distacco e lavatrice, NESSUN legame"))

    def test_senza_ragionamento_solo_la_definizione(self):
        t = s.blocco("l'anti distacco", STATI, S)["blocco_schede"]
        self.assertIn("diversa dal salvavita", t); self.assertNotIn("Legame", t); self.assertNotIn("Storico", t)

    def test_niente_da_dire(self):
        for q, r in (("buongiorno", False), ("perché il cielo è blu?", True), ("ho comprato un frigo", False), ("", True)):
            self.assertIsNone(s.blocco(q, STATI, S, r)["blocco_schede"], q)

    def test_senza_scheda_e_legami(self):
        self.assertIn("Senza scheda: salvavita", s.blocco("perché scatta il salvavita?", STATI, S, True)["blocco_schede"])
        self.assertIn("Anti-distacco agisce su lavastoviglie", s.blocco("che collegamenti ci sono tra i sensori?", STATI, S, True)["blocco_schede"])

    def test_seguito(self):
        self.assertEqual(s.blocco("e perché?", STATI, S, True, ("cos'è l'anti-distacco?",))["schede"], ["anti_distacco"])

    def test_legami_positivi_e_negativi_alla_pari(self):
        t = s.blocco("l'anti-distacco ferma la lavastoviglie o la lavatrice?", STATI, S)["blocco_schede"]
        self.assertIn("e lavastoviglie, legame:", t); self.assertIn("e lavatrice, NESSUN legame:", t)

    def test_scheda_sospesa_non_consegna_il_contenuto(self):
        x = copy.deepcopy(STATI); x[0]["attributes"]["friendly_name"] = "Nuovo nome"
        for stati, motivo in ((x, "ha cambiato nome"), ([], "non c'e' piu'")):
            b = s.blocco("se scatta l'anti-distacco si ferma la lavatrice?", stati, S, True)
            self.assertIsNone(b["blocco_schede"]); self.assertEqual(b["scadute"], ["anti_distacco"]); v = b["blocco_scadute"]
            self.assertIn(motivo, v); self.assertIn("non e' noto", v); self.assertIn("10/01/2026", v)
            for no in ("mette in pausa", "NESSUN legame", "Riscontro", "Legame", "Storico"): self.assertNotIn(no, v)
            for q in ("com'era prima l'anti-distacco?", "come funzionava l\u2019anti-distacco prima della modifica?"):
                v = s.blocco(q, stati, S, True)["blocco_scadute"]
                self.assertIn("Com'era fino al 10/01/2026", v); self.assertIn("mette in pausa la lavastoviglie", v); self.assertIn("non e' noto", v)
        x = copy.deepcopy(STATI); x[0]["state"] = "unavailable"
        self.assertEqual(s.blocco("anti-distacco", x, S)["scadute"], [])
        self.assertIsNone(s.blocco("che collegamenti ci sono tra i sensori?", [], S, True)["blocco_schede"])

    def test_si_chiede_un_ricordo_la_conoscenza_tecnica_resta_fuori(self):
        b = s.blocco("cosa ti avevo detto dell'anti-distacco?", STATI, S, ricordo=True)
        self.assertIsNone(b["blocco_schede"]); self.assertIsNone(b["blocco_scadute"]); self.assertEqual(b["nomi"], ["Anti-distacco"])
        self.assertIn("ricavata leggendo la configurazione", b["fonti"]); self.assertNotIn("lavastoviglie", b["fonti"])
        self.assertIn("sospesa", s.blocco("chi te l'ha detto dell'anti-distacco?", [], S, ricordo=True)["fonti"])
        self.assertIsNone(s.blocco("cosa ti avevo detto del dentista?", STATI, S, ricordo=True)["fonti"])

    def test_la_conclusione_del_registro_va_per_prima(self):
        x = copy.deepcopy(STATI)
        self.assertIn("- Sulla domanda, dal registro: ", s.blocco("chi ha fermato l'anti-distacco?", x, S)["blocco_schede"])
        self.assertNotIn("dal registro:", s.blocco("a cosa serve l'anti-distacco?", x, S)["blocco_schede"])

    def test_un_evento_assente_esclude_solo_se_il_registro_copre(self):
        r = S[0]["riscontri"][0]; ora = datetime(2026, 1, 12, 20, 0).astimezone()
        iso = lambda m: (ora - timedelta(minutes=m)).astimezone(timezone.utc).isoformat()

        def f(ultima=1500, acceso_da=9000, stato="on", fermo_da=13, lava="running", current=0, avvio=9000):
            st = [("sun.sun", "x", avvio, {}), (r["entita"], stato, acceso_da, {"last_triggered": iso(ultima) if ultima is not None else None, "current": current}),
                  (r["fermata"]["stato"], lava, 60, {}), (r["fermata"]["conteggio"], "62", fermo_da, {})]
            return s.riscontro(r, {e: {"entity_id": e, "state": x, "last_changed": iso(min(m, avvio)), "attributes": a} for e, x, m, a in st}, ora)
        self.assertIn("non e' stato l'anti-distacco", f())
        self.assertIn("gli orari coincidono", f(ultima=12.5)); self.assertIn("sta aspettando", f(ultima=12.5, current=1))
        self.assertIn("scattato dopo", f(ultima=5))
        for x in (f(acceso_da=5), f(avvio=20, fermo_da=18), f(lava="power_off"), f(ultima=None), f(stato="unavailable")):
            self.assertIn("ne' confermare ne' escludere", x); self.assertNotIn("non e' stato", x)
        self.assertIn("non copre", f(acceso_da=5)); self.assertIn("non risulta ferma", f(fermo_da=1))
        self.assertIn("coincidono", f(ultima=1, fermo_da=1)); self.assertIn("disattivata", f(stato="off"))

    def test_gli_esiti_sono_codici_e_ogni_codice_ha_la_sua_frase(self):
        r = S[0]["riscontri"][0]; v = s.valuta(r, {})
        self.assertEqual((v["esito"], v["causa"]["id"]), ("NON_LEGGIBILE", "load_shedding"))
        with open(s.__file__, encoding="utf-8") as x: sorgente = x.read()
        for c in schede_it.ESITI: self.assertIn('"%s"' % c, sorgente); self.assertTrue(schede_it.conclusione({"esito": c}))
        self.assertIsNone(schede_it.conclusione({"esito": "SOLO_ULTIMA"}))
        for casa in ("Conclusione:", "l'anti-distacco", "avanza"): self.assertNotIn(casa, sorgente)       # niente frasi rilette, niente nomi di questa casa

    def test_un_altra_causa_in_un_altra_casa(self):
        x = {"esito": "ESCLUSA", "causa": {"nome": "il timer", "di": "del timer"}}
        self.assertIn("non e' stato il timer;", schede_it.conclusione(x)); self.assertIn("questa automazione", schede_it.conclusione({"esito": "ESCLUSA"}))

    def test_fatti_e_frase_devono_dire_gli_stessi_numeri(self):
        q = lambda g, v, u, **k: dict(k, quantity=g, value=v, unit=u)
        testo = "controlla ogni 3 minuti, riparte sotto 2400 W, dopo 3 ore smette, dalle 22:30."
        f = lambda *x: [{"id": "a", "subject": "b", "predicate": "c", "x": list(x)}]
        buoni = [q("interval", 3, "min"), q("grid_import", 2400, "W", op="<"), q("duration", 3, "h"), q("time_of_day", 1350, "clock")]
        self.assertEqual(fatti.controlla(f(*buoni), testo), [])
        for guasto, atteso in ((q("attempts", 3, "h"), "non si misura"), (q("attempts", 3, "count"), "3.0 h solo nella frase"), (q("duration", 3, "min"), "3.0 h solo nella frase"),
                               (q("grid_import", 3, "h"), "non si misura"), (q("duration", 4, "h"), "solo nei fatti"), (q("duration", 3, "h", op="circa"), "operatore")):
            self.assertIn(atteso, " ".join(fatti.controlla(f(*(buoni[:2] + [guasto] + buoni[3:])), testo)), guasto)
        self.assertEqual(len(fatti.controlla(f(*buoni) * 2, testo)), 1)
        x = copy.deepcopy(S); x[0]["funzione"][0]["fatti"][0]["n"] = q("duration", 3, "h"); self.assertEqual(len(s.controlla(x)), 1)

    def test_chi_te_l_ha_detto_ritrova_la_scheda_di_prima(self):
        x = copy.deepcopy(S); x[0]["sospesa"] = "l'automazione e' cambiata"; st = list(STATI.values()) if isinstance(STATI, dict) else STATI
        r = s.blocco("e chi te l'ha detto?", st, x, prima=("l'anti-distacco stacca anche il forno?",), ricordo=True)
        self.assertEqual(r["schede"], [x[0]["id"]]); self.assertIn("controllo automatico", r["fonti"]); self.assertIsNone(r["blocco_schede"])
        self.assertEqual(s.blocco("ciao, come va?", st, x, prima=("l'anti-distacco stacca anche il forno?",))["schede"], [])

    def test_dove_si_ferma_un_dato(self):
        V = lambda d, h, eu=False, **k: dict({"che": "x", "dispositivo": d, "ha": h, "euri": eu, "prove": {"dispositivo": "utente", "ha": "configurazione"}, "verificato": "2026-12-28"}, **k)
        c = lambda v, st={}: disponibilita.codice(v, st)
        self.assertEqual([c(V("SI", "NO")), c(V("SI", "SI")), c(V("NON_VERIFICATO", "NO")), c(V("NO", "NO")), c(disponibilita.da_nome("x"))],
                         ["NON_IN_HA", "NON_PASSATO", "NON_IN_HA_DISPOSITIVO_IGNOTO", "NON_MISURATO", "NON_VERIFICATO"])
        l = V("SI", "SI", True, entita="sensor.a")
        self.assertEqual([c(l, {"sensor.a": {"state": z}}) for z in ("3", "0", "unknown", "unavailable")] + [c(l)], ["LEGGIBILE"] * 2 + ["ORA_NON_LEGGIBILE"] * 3)
        for d in disponibilita.RISPOSTE:            # che un dato non esista si dice solo quando e' provato
            for h in disponibilita.RISPOSTE:
                self.assertEqual("nessuno lo misura" in schede_it.disponibilita([(V(d, h), c(V(d, h)))]), d == "NO" and h != "SI", (d, h))
        self.assertEqual(disponibilita.controlla(V("SI", "NO")), []); self.assertEqual(disponibilita.controlla(disponibilita.da_nome("x")), [])
        for g in (V("NO", "SI"), V("SI", "NO", True, entita="a"), V("SI", "SI", True), V("FORSE", "NO"), dict(V("NO", "NO"), prove={"ha": "configurazione"}), V("SI", "NO", verificato="ieri")):
            self.assertTrue(disponibilita.controlla(g), g)
        x = copy.deepcopy(S); x[0]["misure"] = [V("SI", "NO")]; self.assertEqual(s.controlla(x), []); self.assertIn("Dati che non arrivano: x: l'apparecchio lo conosce", s.rendi(x[0], False, {}))

    def test_impronte(self):
        a = {"triggers": [{"above": 3200}], "description": "x"}; e = "automation.anti_distacco_contatore"
        x = copy.deepcopy(S); x[0]["impronte"] = {e: v.impronta(a)}
        self.assertEqual(v.confronta(x, STATI, {e: dict(a, description="y")}), {})
        self.assertIn("e' cambiata", v.confronta(x, STATI, {e: {"triggers": [{"above": 3000}]}})["anti_distacco"])
        self.assertIn("e' cambiata", v.confronta(x, STATI, {})["anti_distacco"])


if __name__ == "__main__":
    unittest.main()
