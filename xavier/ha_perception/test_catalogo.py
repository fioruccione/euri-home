import re, unittest
from datetime import datetime, timedelta, timezone

import catalogo as c
from ha_read import CASA

OGG = CASA["oggetti"]
ADESSO = datetime.now().astimezone().replace(hour=17, minute=0, second=0, microsecond=0)


def e(eid, s, ore=1.0, u=None):
    t = (ADESSO - timedelta(hours=ore)).astimezone(timezone.utc).isoformat()
    return {"entity_id": eid, "state": s, "last_changed": t, "attributes": {"unit_of_measurement": u}}


STATI = [e("sun.sun", "x", 10), e("switch.acquario", "on", 2), e("sensor.acquario_potenza", "15.9", 0, "W"),
         e("switch.climatizzatore", "on", 9.95), e("sensor.climatizzatore_potenza", "0.0084", 0, "kW"),
         e("binary_sensor.lavatrice", "off", 2), e("sensor.lavatrice_minuti", "3", 3, "min"),
         e("switch.luce_cucina", "on"), e("switch.luce_cantina", "off"), e("light.terrazza", "unavailable"),
         e("switch.portone_garage", "on", 3), e("binary_sensor.garage_movimento", "off", 1),
         e("image.garage_ultima_immagine_motion", "unknown", 10)]


def con(*nuovi):
    n = {x["entity_id"]: x for x in nuovi}
    return [n.get(x["entity_id"], x) for x in STATI]


def b(t, stati=STATI, prima=()):
    return c.blocco(t, stati, OGG, prima, ADESSO)


class Catalogo(unittest.TestCase):
    def test_solo_l_oggetto_nominato(self):
        r = b("Com'è l'ACQUARIO?")
        self.assertEqual(r["oggetti"], ["Acquario (cantina)"])
        self.assertIn("presa: accesa (almeno dalle 15:00 di oggi)", r["blocco"])
        self.assertIn("potenza: 16 W", r["blocco"])
        self.assertIn("Dati che non arrivano: temperatura dell'acqua: a Euri non arriva; se esista altrove", r["blocco"])
        self.assertNotIn("Climatizzatore", r["blocco"])

    def test_niente_da_dire(self):
        for t in ("buongiorno", "e la ps4?", "ieri abbiamo visto un film", "", "lucertola"):
            self.assertIsNone(b(t, prima=("com'è l'acquario?",) if t.startswith("e la") else ())["blocco"], t)

    def test_seguito(self):
        prima = ("com'è l'acquario?", "e quanto consuma?")
        self.assertEqual(b("e da quanto è acceso?", prima=prima)["oggetti"], ["Acquario (cantina)"])
        self.assertEqual(b("e da quanto è acceso?")["oggetti"], [])
        self.assertEqual(b("e il portone?", prima=prima)["oggetti"], ["Portone del garage"])
        self.assertEqual(b("e adesso?", prima=("com'è l'acquario?", "che bel film ieri"))["oggetti"], [])

    def test_riavvio_di_home_assistant(self):
        self.assertIn("prima non si sa", b("il climatizzatore?")["blocco"])
        self.assertNotIn("prima non si sa", b("l'acquario?")["blocco"])

    def test_kw_e_attesa(self):
        self.assertIn("8 W (in attesa", b("il climatizzatore è acceso?")["blocco"])
        self.assertNotIn("in attesa", b("clima", con(e("sensor.climatizzatore_potenza", "745", 0, "W")))["blocco"] or "")

    def test_lavatrice_spenta_senza_minuti(self):
        self.assertNotIn("minuti", b("la lavatrice ha finito?")["blocco"])
        self.assertIn("minuti rimasti: 3 minuti", b("lavatrice", con(e("binary_sensor.lavatrice", "on")))["blocco"])

    def test_stato_tradotto_e_minuti_solo_se_lavora(self):
        o = [{"nome": "L", "parole": ["lavello"], "voci": [{"nome": "stato", "entita": "sensor.s", "tipo": "testo", "parole": {"cancel": "nessun lavaggio in corso"}},
                                                           {"nome": "tempo rimasto", "entita": "sensor.m", "tipo": "minuti", "se_stato": {"sensor.s": ["running"]}}]}]
        f = lambda st: c.blocco("lavello", [e("sensor.s", st), e("sensor.m", "235", 1, "min")], o, (), ADESSO)["blocco"]
        self.assertIn("nessun lavaggio in corso", f("cancel")); self.assertNotIn("235", f("cancel")); self.assertIn("235 minuti", f("running")); self.assertIn("stato: error", f("error"))

    def test_gruppo(self):
        t = b("quali luci sono accese?")["blocco"]
        self.assertIn("accese: cucina; spente: cantina; non raggiungibili: terrazza", t)

    def test_portone_non_si_dice_aperto(self):
        t = b("il portone è aperto?")["blocco"]
        self.assertIn("con corrente", t); self.assertIn("Dati che non arrivano: se il portone", t); self.assertNotIn("misurato", t)

    def test_movimento_non_e_il_ricollegamento(self):
        self.assertIn("nessun orario di movimento registrato", b("movimento in garage?")["blocco"])
        i = e("image.garage_ultima_immagine_motion", (ADESSO - timedelta(days=1)).strftime("%Y-%m-%dT13:15:41"))
        self.assertIn("registrato alle 13:15 di ieri", b("telecamera", con(i))["blocco"])
        self.assertIn("IN CORSO", b("telecamere", con(e("binary_sensor.garage_movimento", "on")))["blocco"])

    def test_non_disponibile(self):
        for s in ("unavailable", "unknown"):
            t = b("acquario", con(e("switch.acquario", s), e("sensor.acquario_potenza", s)))["blocco"]
            self.assertIn("non raggiungibile adesso", t); self.assertNotIn(" W", t)
        self.assertIn("non raggiungibile adesso", b("acquario", [])["blocco"])
        self.assertIn("potenza: non disponibile", b("acquario", con(e("sensor.acquario_potenza", "nan")))["blocco"])

    def test_elenco_e_tetto(self):
        t = b("quali sensori puoi leggere?")
        self.assertEqual(t["elenco"], [o["nome"] for o in OGG]); self.assertIsNone(t["blocco"])
        self.assertNotIn("elenco", b("com'è l'acquario?"))
        self.assertEqual(len(b("acquario, lavatrice, luci, portone e telecamere")["oggetti"]), c.MAX_OGGETTI)

    def test_configurazione(self):
        self.assertIn("switch.luce_cantina", c.entita(OGG))
        for o in OGG:
            for p in o["parole"]:
                re.compile(p)
                self.assertEqual(p, p.lower())


if __name__ == "__main__":
    unittest.main()
