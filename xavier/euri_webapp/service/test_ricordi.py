"""Date vere accanto ai ricordi e onesta' quando il ricordo manca."""
import time
import unittest

import euri_service as e
from tempo import date_vere, nota_date


def T(g, h, m=0):
    return time.mktime((2026, 12, g, h, m, 0, 0, 0, -1))


ADESSO = T(26, 10, 27)


def rec(chiede=True, *righe):
    return {"chiede_ricordo": chiede, "verbatim": [
        {"chi": "tu", "stato": "evidenza", "provenienza": "detto da te", "quando": "x", "quando_ts": t, "testo": x}
        for t, x in righe]}


class Ricordi(unittest.TestCase):
    def test_domani_di_ieri_e_oggi(self):
        self.assertEqual(date_vere("domani vado a vedere un film", T(25, 22, 11), ADESSO),
                         [("domani", "sabato 26 dicembre, cioè OGGI: programma di oggi, forse ancora da fare")])
        self.assertEqual(nota_date("domani vado", T(26, 9), ADESSO), "")      # scritto oggi: vale gia'
        self.assertEqual(date_vere("dopodomani", T(25, 23, 59), ADESSO)[0][1], "domenica 27 dicembre, cioè domani")
        self.assertEqual(date_vere("domani", T(20, 9), ADESSO)[0][1], "lunedì 21 dicembre, cioè 5 giorni fa (GIA' PASSATO)")

    def test_blocco_in_ordine_di_tempo(self):
        b = e.costruisci_blocco_ricordi(rec(True, (T(25, 22, 13), "bentornati al sud"),
                                            (T(25, 22, 11), "domani vado a vedere un film")), [], None, ADESSO)
        self.assertLess(b.index("vado a vedere"), b.index("bentornati"))
        self.assertIn("venerdì 25 dicembre, cioè ieri, 22:11", b)
        self.assertIn("«domani» = sabato 26 dicembre, cioè OGGI", b)

    def test_impegni_accanto_al_messaggio_con_il_giorno_vero(self):
        r = dict(rec(False), impegni=[{"testo": "Cena da Marta", "giorno": "2026-12-26", "ora": "20:00"}, {"testo": "Gita al lago", "giorno": "2026-12-27", "ora": ""}])
        m = e.componi_messaggi([], "a che ora ci vediamo?", "Salotto: 20 gradi", r, None, ADESSO)
        self.assertIn("sabato 26 dicembre, cioè OGGI, alle 20:00: Cena da Marta\n- domenica 27 dicembre, cioè domani: Gita al lago", m[-2]["content"])
        self.assertIn("altrimenti ignorali", m[-2]["content"]); self.assertNotIn("Marta", m[0]["content"])
        m = e.componi_messaggi([], "ti ricordi dove andiamo stasera?", None, dict(r, chiede_ricordo=True), None, ADESSO)
        self.assertIn(e.GUIDA_RICORDO, m[-2]["content"]); self.assertIn("Cena da Marta", m[-2]["content"])
        self.assertIsNone(e.costruisci_blocco_ricordi(rec(False), [], None, ADESSO))        # senza impegni, tutto come prima

    def test_confermati_in_testa_e_canali_fuori(self):
        r = dict(rec(False, (T(23, 9), "la caldaia sta in cantina"), (T(23, 9), "il canale 1 e' la linea prese")),
                 fatti=[{"testo": "La caldaia sta in garage", "stato": "evidenza"}])
        b = e.costruisci_blocco_ricordi(r, [], None, ADESSO)
        self.assertLess(b.index("COSE CERTE"), b.index("cantina")); self.assertNotIn("canale", b)
        m = e.componi_messaggi([], "dove sta la caldaia?", None, dict(r, verbatim=[]), None, ADESSO)
        self.assertIn("garage", m[-2]["content"])

    def test_ricordo_mancante(self):
        m = e.componi_messaggi([], "si parlava di mare, ricordi?", None, rec(True), None, ADESSO)
        self.assertIn("non dire che te lo ricordi", m[-2]["content"])
        m = e.componi_messaggi([], "ciao", None, rec(False), None, ADESSO)
        self.assertNotIn("ricordare", m[-2]["content"])

    def test_history_dei_giorni_scorsi(self):
        h = [{"role": "user", "content": "domani vado al mare", "t": T(25, 20)},
             {"role": "assistant", "content": "Domani? Bello.", "t": T(25, 20)}]
        m = e.componi_messaggi(h, "ciao", None, None, None, ADESSO)
        self.assertIn("cioè OGGI", m[1]["content"])
        self.assertEqual(m[2]["content"], "Domani? Bello.")
        self.assertEqual(h[0]["content"], "domani vado al mare")


if __name__ == "__main__":
    unittest.main()
