#!/usr/bin/env python3
import unittest
from datetime import date, datetime
import tempo as t, euri_service as e
E = lambda *a: datetime(*a).timestamp()
N = E(2026, 12, 25, 21, 51)
VECCHIO = "Mi dispiace, ma **non posso saperlo**: non ho orologio né accesso al calendario."


class Tempo(unittest.TestCase):
    def test_blocco(self):
        b = t.blocco_tempo(N, E(2026, 12, 25, 21, 18))
        for x in ("- ora: 21:51, sera", "- oggi: venerdì 25 dicembre 2026 (Natale, giorno festivo)", "- ieri: giovedì 24 dicembre 2026\n",
                  "- domani: sabato 26 dicembre 2026 (Santo Stefano, giorno festivo)", "Santo Stefano, sabato 26 dicembre 2026, domani",
                  "Capodanno, venerdì 1º gennaio 2027, tra 7 giorni", "precedente: oggi, venerdì 25 dicembre 2026 alle 21:18, 33 minuti fa"):
            self.assertIn(x, b)
        self.assertIn("ieri, venerdì 25 dicembre 2026 alle 21:18, circa 10 ore fa", t.blocco_tempo(E(2026, 12, 26, 7, 30), E(2026, 12, 25, 21, 18)))
        for u in (None, 0, N + 99):
            self.assertNotIn("messaggio precedente:", t.blocco_tempo(N, u))

    def test_calendario(self):
        self.assertEqual([t.pasqua(a) for a in (2024, 2025, 2026, 2027)],
                         [date(2024, 3, 31), date(2025, 4, 20), date(2026, 4, 5), date(2027, 3, 28)])
        self.assertEqual(t.festa(date(2026, 4, 6)), "Pasquetta")
        self.assertIn("domani: venerdì 1º gennaio 2027 (Capodanno", t.blocco_tempo(E(2026, 12, 31, 23, 59)))

    def test_risposte_dirette(self):
        ora, giorno = "Sono le 21:51.", "Oggi è venerdì 25 dicembre 2026, Natale."
        for q in ("Che ore sono?", "che ora è", "Euri, mi sai dire che ore sono adesso?", "Ciao Euri! Sai l’ora?"):
            self.assertEqual(t.risposta_tempo(q, N), ora, q)
        for q in ("Che giorno è oggi?", "Oggi che giorno è?", "che data è", "quanti ne abbiamo oggi?", "in che giorno siamo"):
            self.assertEqual(t.risposta_tempo(q, N), giorno, q)
        for q in ("che ore sono e che giorno è?", "Che giorno è oggi e che ora è?"):
            self.assertIn("21:51 di venerdì 25", t.risposta_tempo(q, N), q)
        self.assertEqual(t.risposta_tempo("che ore sono", E(2026, 1, 7, 1, 5)), "È l'1:05.")
        self.assertEqual(t.risposta_tempo("che ore sono", E(2026, 1, 7, 0, 0)), "È mezzanotte.")

    def test_conto_alla_rovescia(self):
        f = lambda q, n=N: t.risposta_tempo(q, n)
        self.assertEqual(f("Quanti giorni mancano a Capodanno?"), "Mancano 7 giorni: Capodanno è venerdì 1º gennaio 2027.")
        self.assertEqual(f("quanto manca a Santo Stefano?"), "Manca 1 giorno: Santo Stefano è sabato 26 dicembre 2026.")
        self.assertIn("93 giorni: Pasqua è domenica 28 marzo 2027", f("Euri, quanti giorni mancano alla Pasqua?"))
        self.assertIn("Befana è mercoledì 6 gennaio", f("quanto manca alla befana?"))
        self.assertIn("è oggi", f("quanto manca a Natale?")); self.assertIn("Mancano 364", f("quanto manca a Natale?", E(2026, 12, 26, 9, 0)))
        for q in ("quanto manca alle 23?", "quanto manca a Natale e cosa regalo a Flora?"):
            self.assertIsNone(f(q))

    def test_il_resto_va_al_modello(self):
        for q in ("che giorno è domani?", "che ore sono a Tokyo?", "se sapessi che ore sono non sarebbe meglio?",
                  "Adesso sono le 21:07", "che giorno è Pasqua?", "ora", "oggi", "", "che temperatura c'è adesso?",
                  "com'è andata oggi?", "a che ora si accende il clima?"):
            self.assertIsNone(t.risposta_tempo(q, N), q)

    def test_vecchio_limite_tolto(self):
        h = [{"role": "user", "content": "sai l'ora di cena?", "t": N - 60}, {"role": "assistant", "content": VECCHIO, "t": N - 60},
             {"role": "user", "content": "ciao", "t": N - 30}, {"role": "assistant", "content": "Ciao, non fa freddo ora.", "t": N - 30}]
        h += [{"role": "user", "content": "Adesso sono le 21:07 del 25 dicembre 2026"}, {"role": "assistant", "content": "Ottimo, grazie."}]
        h[-1]["t"] = N - 20
        m = e.componi_messaggi(h, "come va?", "", None, None, N)
        self.assertEqual([x["content"] for x in m[1:-2]], ["ciao", "Ciao, non fa freddo ora."])
        self.assertTrue(all(set(x) == {"role", "content"} for x in m))      # niente campi interni al modello
        self.assertIn("DATA E ORA DI ADESSO", m[-2]["content"]); self.assertEqual(len(h), 6)
        self.assertIsNone(e.costruisci_blocco_ricordi({"verbatim": [{"chi": "Euri", "testo": VECCHIO}]}, []))

    def test_history_senza_orario(self):
        m = e.componi_messaggi([{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}], "c", "", None, None, N)
        self.assertNotIn("messaggio precedente:", m[-2]["content"])


if __name__ == "__main__":
    unittest.main()
