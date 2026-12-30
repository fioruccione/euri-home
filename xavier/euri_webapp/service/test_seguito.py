"""Una frase breve che prosegue il discorso: Euri riceve i dati dell'argomento e gli ultimi scambi."""
import unittest
import euri_service as e

CAP = {"temperatura": ["cucina"], "riscaldamento": ["soggiorno"], "consumi": ["produzione del fotovoltaico"]}
STORIA = [{"role": r, "content": "%s %d" % (r, i), "t": 1000.0} for i in range(5) for r in ("user", "assistant")]


class Seguito(unittest.TestCase):
    def m(self, msg, **serie): return e.componi_messaggi(STORIA, msg, "", None, dict({"capacita": CAP}, **serie), 1010.0)

    def test_con_i_dati_restano_gli_ultimi_scambi(self):
        m = self.m("tu li puoi vedere", metrica="consumi", blocco="DATI X", seguito=True)
        self.assertEqual([x["content"] for x in m[1:-2]][0][:6], "user 2"); self.assertEqual(len(m), 9)
        self.assertIn("DATI X", m[-2]["content"]); self.assertIn("prosegue il discorso", m[-2]["content"])

    def test_una_domanda_completa_resta_sola(self):
        m = self.m("quanto ha prodotto ieri il fotovoltaico?", metrica="consumi", blocco="DATI X")
        self.assertEqual(len(m), 3); self.assertNotIn("prosegue il discorso", m[-2]["content"])

    def test_senza_dati_sa_che_cosa_puo_vedere(self):
        t = self.m("stavamo parlando di fotovoltaico", argomento={"nome": "produzione del fotovoltaico", "consumi": True})[-2]["content"]
        self.assertIn("Il discorso riguarda: produzione del fotovoltaico", t); self.assertNotIn("indicare ambiente", t)
        self.assertNotIn("Il discorso riguarda", self.m("ciao")[-2]["content"])


if __name__ == "__main__": unittest.main()
