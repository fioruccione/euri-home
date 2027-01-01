#!/usr/bin/env python3
"""Precedenza delle informazioni nel contesto di Euri (stdlib, anche Python 3.8)."""
import unittest
import euri_service as e

LIMITE = ("Mi dispiace, ma non ho accesso a un registro storico delle temperature. "
          "La valvola segna 22 °C.")
CONSUMI = "Per il riscaldamento va bene. Non ho lo storico dei consumi elettrici."
STORIA = [{"role": "user", "content": "Analizza lo storico"}, {"role": "assistant", "content": LIMITE},
          {"role": "user", "content": "e i consumi?"}, {"role": "assistant", "content": CONSUMI}]
CAP = {"temperatura": ["soggiorno", "camera di Saverio"], "riscaldamento": ["soggiorno"]}


class Precedenza(unittest.TestCase):
    def test_limite_superato_tolto_se_capacita_presente(self):
        prima = [dict(h) for h in STORIA]
        m = e.componi_messaggi(STORIA, "ciao", "", None, {"capacita": CAP, "blocco": None})
        t = "\n".join(x["content"] for x in m[1:])
        self.assertNotIn("non ho accesso", t)
        self.assertNotIn("Analizza lo storico", t)            # via anche la domanda: niente orfani
        self.assertIn(CONSUMI, t)                              # gli altri scambi restano
        self.assertEqual(STORIA, prima)                       # la history originale non cambia

    def test_limite_ancora_vero_resta(self):
        self.assertFalse(e._nega_storico(CONSUMI))
        self.assertFalse(e._nega_storico("In soggiorno ci sono 19 °C, non serve altro."))

    def test_senza_capacita_il_limite_vale(self):
        for serie in (None, {"capacita": {}, "blocco": None}):
            m = e.componi_messaggi(STORIA, "ciao", "", None, serie)
            self.assertIn(LIMITE, [x["content"] for x in m])
            self.assertIn("non e' raggiungibile", m[-2]["content"])

    def test_ordine_dati_attuali_dopo_la_storia(self):
        m = e.componi_messaggi(STORIA, "e adesso?", "clima", None, {"capacita": CAP, "blocco": None})
        self.assertEqual(m[-1], {"role": "user", "content": "e adesso?"})
        for x in ("STATO CASA", "CAPACITA' ATTUALI"):
            self.assertIn(x, m[-2]["content"])
        self.assertEqual([x["role"] for x in m[1:-2]], ["user", "assistant"])

    def test_analisi_del_passato_senza_valori_istantanei(self):
        t = lambda msg, b: e.componi_messaggi([], msg, "clima", None, {"capacita": CAP, "blocco": b})[-2]["content"]
        self.assertNotIn("STATO CASA (", t("ultimi 7 giorni?", "BLOCCO"))
        self.assertIn("STATO CASA (", t("che tempo fa?", None))

    def test_storia_accorciata_a_blocchi(self):
        h, inizi = [], []
        for i in range(40):
            h += [{"role": "user", "content": "u%d" % i}, {"role": "assistant", "content": "a%d" % i}]
            e.accorcia(h); inizi.append(h[0]["content"])
            self.assertLessEqual(len(h), e.HISTORY_MAX + 8); self.assertEqual(h[0]["role"], "user")
            self.assertEqual(h[-1]["content"], "a%d" % i)
        self.assertLess(len(set(inizi)), 12)                       # l'inizio cambia di rado, non a ogni scambio
        g = [{"role": r, "content": "x" * 900} for r in ("user", "assistant") * 6]
        e.accorcia(g); self.assertLessEqual(sum(len(x["content"]) for x in g), e.STORIA_CAR * 0.7)

    def test_oggetti_nominati(self):
        t = lambda msg, serie, o="- Acquario: 16 W": e.componi_messaggi([], msg, "clima", None, dict(serie, capacita=CAP), None, o)[-2]["content"]
        self.assertIn("- Acquario: 16 W", t("e l'acquario?", {"blocco": None}))
        self.assertNotIn("Acquario", t("acquario negli ultimi 7 giorni", {"blocco": "B"}))
        self.assertIn("Acquario", t("acquario ieri e adesso", {"blocco": "B"}))
        self.assertNotIn("OGGETTI DI CASA", t("ciao", {"blocco": None}, None))

    def test_elenco_degli_oggetti(self):
        t = e.risposta_elenco({"blocco": None, "elenco": ["Acquario", "Finestrone"]})
        self.assertIn("- Acquario\n- Finestrone\n", t)
        for x in (None, {}, {"blocco": "- Acquario: 16 W"}):
            self.assertIsNone(e.risposta_elenco(x))

    def test_elenco_solo_cio_che_c_e(self):
        t = lambda *v: e.risposta_elenco({"elenco": ["Lampada"], "insieme": list(v)})
        self.assertNotIn("In più", t())
        self.assertIn("In più vedo temperature. Chiedimi", t("temperature"))
        self.assertIn("In più vedo temperature, riscaldamento, energia elettrica e gas. Chiedimi", t("temperature", "riscaldamento", "energia elettrica", "gas"))

    def test_capacita_di_un_altra_casa(self):
        r = lambda **c: e.risposta_capacita({"capacita": dict(c, diario=["x"]), "domanda_capacita": True})
        b = lambda **c: e.blocco_capacita({"capacita": dict(c, diario=["x"]), "blocco": None}, "ciao")
        studio = r(temperatura=["studio"], riscaldamento=[], consumi=[], valvole=False)
        self.assertIn("la temperatura (studio)", studio)
        for assente in ("soggiorno", "camere", "Riscaldamento", "Consumi"): self.assertNotIn(assente, studio)
        self.assertIn("quanto abbiamo consumato", r(temperatura=[], riscaldamento=[], consumi=["gas"]))
        self.assertTrue(r(temperatura=[], riscaldamento=[], consumi=[]).startswith("Non ancora"))
        self.assertIn("non ha ancora dati", b(temperatura=[], riscaldamento=[]))
        self.assertIn("delle temperature di studio.", b(temperatura=["studio"], riscaldamento=[]))
        self.assertIn("delle temperature di a e allo storico del riscaldamento di b.", b(temperatura=["a"], riscaldamento=["b"]))
        qui = r(temperatura=["soggiorno", "camera"], riscaldamento=["soggiorno"], valvole=True)
        self.assertIn("«com'è andato il riscaldamento in soggiorno negli ultimi 7 giorni?». Nelle camere", qui)

    def test_catalogo_irraggiungibile(self):
        vero, e.CASA = e.CASA, e.urlparse("http://127.0.0.1:9")
        try:
            self.assertIsNone(e.fetch_oggetti("acquario"))
        finally:
            e.CASA = vero

    def test_stato_casa_nomina_il_soggiorno(self):
        c = e.nomina_ambienti("Clima: Primo piano (termostato WiFi): target=18 °C; Termostato piano terra: attuale=18.5 °C")
        self.assertIn("(termostato del soggiorno): attuale=18.5", c)
        self.assertIn("non e' il soggiorno): target=18", c)

    def test_history_entro_il_tetto(self):
        h = [{"role": r, "content": "x" * 100} for r in ("user", "assistant")] * 5
        out = e.entro_limite(h, 450)
        self.assertEqual([x["role"] for x in out], ["user", "assistant"] * 2)
        self.assertEqual(e.entro_limite(h, 5000), h)

    def test_limite_consumi_solo_se_pertinente(self):
        serie = {"capacita": CAP, "blocco": None}
        self.assertNotIn("consumi", e.blocco_capacita(serie, "hai accesso allo storico?"))
        self.assertIn("consumi", e.blocco_capacita(serie, "quanto abbiamo consumato?"))

    def test_domande_recenti(self):
        h = [{"role": r, "content": c, "t": t} for r, c, t in (
            ("user", "vecchia", 0), ("user", "a", 9000), ("assistant", "x", 9001), ("user", "b", 9900))]
        self.assertEqual(e.domande_recenti(h, 10000), ["a", "b"])

    def test_storico_dei_consumi(self):
        cap = dict(CAP, consumi=["gas consumato (stima)"])
        nega = ("Guarda, devo essere onesta: sul gas non posso darti un dato preciso. Come ti dicevo, per i consumi "
                "elettrici e del gas ho solo i valori istantanei, quindi non riesco a vedere la cronologia.")
        t = e.blocco_capacita({"capacita": cap, "blocco": None}, "quanto abbiamo consumato?")
        self.assertIn("storico giornaliero", t); self.assertNotIn("solo i valori istantanei", t)
        self.assertTrue(e._nega_storico(nega, cap)); self.assertFalse(e._nega_storico(nega, CAP))
        h = [{"role": "user", "content": "e il gas?"}, {"role": "assistant", "content": nega}]
        self.assertEqual(e.storia_attuale(h, cap), []); self.assertEqual(e.storia_attuale(h, CAP), h)
        m = e.componi_messaggi(h, "come va il gas?", "clima", None, {"capacita": cap, "blocco": "B", "metrica": "consumi"})
        self.assertIn(e.GUIDA_CONSUMI, m[-2]["content"]); self.assertNotIn(e.GUIDA_STORICO, m[-2]["content"])
        self.assertIn("Consumi", e.risposta_capacita({"capacita": cap, "domanda_capacita": True}))

    def test_capacita_risposta_dal_codice(self):
        self.assertIn("Sì", e.risposta_capacita({"capacita": CAP, "domanda_capacita": True}))
        for x in (None, {"capacita": {}, "domanda_capacita": True}, {"capacita": CAP, "domanda_capacita": False}):
            self.assertIsNone(e.risposta_capacita(x))

    def test_domanda_completa_senza_history(self):
        rec = {"verbatim": [{"chi": "tu", "testo": "27 ore sopra"}]}
        a = e.componi_messaggi(STORIA, "ultimi 7 giorni?", "clima", rec, {"capacita": CAP, "blocco": "BLOCCO"})
        self.assertEqual([x["role"] for x in a], ["system", "system", "user"])
        self.assertIn("BLOCCO", a[1]["content"]); self.assertIn("COME RISPONDERE", a[1]["content"])
        b = e.componi_messaggi(STORIA, "Che temperatura c'è adesso?", "clima", None, {"capacita": CAP})
        self.assertEqual(len(b), 3)
        self.assertGreater(len(e.componi_messaggi(STORIA, "e adesso in cucina?", "clima", None, {"capacita": CAP})), 3)

    def test_commento_tiene_la_conversazione_e_non_fa_rapporti(self):
        m = e.componi_messaggi(STORIA, "stanotte faceva caldo", "clima", None,
                               {"capacita": CAP, "blocco": "BLOCCO", "commento": True})
        self.assertGreater(len(m), 3)                          # il filo del discorso resta
        self.assertIn("NON ha chiesto un rapporto", m[-2]["content"])
        self.assertNotIn("STATO CASA (", m[-2]["content"])     # i valori di adesso non sono la notte

    def test_racconto_sulle_temperature_senza_valori_di_adesso(self):
        f = lambda msg, r: e.componi_messaggi([], msg, "clima", None, {"capacita": CAP, "blocco": None, "racconto": r})[-2]["content"]
        self.assertNotIn("STATO CASA (", f("le valvole sono poco affidabili", True))
        self.assertIn("STATO CASA (", f("dimmi la temperatura in cucina", False))
        self.assertIn("STATO CASA (", f("adesso la temperatura e' giusta", True))
        self.assertIn("STATO CASA (", f("ho lasciato le luci accese", True))

    def test_storico_non_offerto_se_non_richiesto(self):
        serie = {"capacita": CAP, "blocco": None}
        self.assertIn("senza proporre", e.blocco_capacita(serie, "le valvole sono poco affidabili"))
        self.assertIn("segna PIU'", e.blocco_capacita(serie, "le valvole sono poco affidabili"))
        self.assertNotIn("segna PIU'", e.blocco_capacita(serie, "che bella giornata"))
        self.assertIn("invitalo", e.blocco_capacita(serie, "puoi guardare le temperature?"))

    def test_rele_del_garage_non_dice_aperto(self):
        casa = "Luci accese: Terrazza\nDispositivi/rele' accesi: Quadro rete, Portone garage, Garage Audio"
        t = e.nomina_ambienti(casa)
        self.assertIn("NON si sa se il portone e' aperto o chiuso), Garage Audio", t)
        self.assertEqual(t.count("Portone garage"), 1)
        altro = "Aperture: Portone garage=chiuso"          # un vero sensore resta com'e'
        self.assertEqual(e.nomina_ambienti(altro), altro)

    def test_ricordi_di_euri_non_prevalgono(self):
        rec = {"verbatim": [{"chi": "Euri", "testo": LIMITE}, {"chi": "tu", "testo": "fa freddo in camera"}]}
        b = e.costruisci_blocco_ricordi(rec, [], {"capacita": CAP, "blocco": None})
        self.assertNotIn("registro", b); self.assertIn("fa freddo", b)
        self.assertIn("registro", e.costruisci_blocco_ricordi(rec, [], None))


if __name__ == "__main__":
    unittest.main()
