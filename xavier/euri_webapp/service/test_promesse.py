import unittest

from promesse import Filtro, ONESTA, e_promessa, senza_promesse


def passa(testo, n=3):
    f = Filtro(); out = ""
    for i in range(0, len(testo), n):
        out += f.dai(testo[i:i + n])
    return out + f.chiudi()


class Promesse(unittest.TestCase):
    def test_promesse_vere(self):
        for t in ("Volete che tenga d'occhio la temperatura o i consumi mentre siete fuori?",
                  "Ti serve che tenga d'occhio qualcosa in particolare?", "Le dirò che mi fa piacere!",
                  "Praticamente faccio la guardia alla casa.", "Posso tenermi il promemoria dell'orario.",
                  "Se succede qualcosa ti avviso.", "Non preoccuparti, monitoro io i consumi.",
                  "Domani potrei ricordarti l’orario del film."):
            self.assertTrue(e_promessa(t), t)

    def test_frasi_da_lasciare(self):
        for t in ("Non posso tenere d'occhio la casa da sola.", "Ti conviene tenere d'occhio la caldaia.",
                  "Purtroppo non posso avvisarti.", "Tieni d'occhio il meteo!", "Dille che mi fa piacere.",
                  "Ti ricordo che oggi è Santo Stefano.", "Tutto sotto controllo.",
                  "Non ho la possibilità di impostare promemoria.", "Il consumo è di 1.26 kW."):
            self.assertFalse(e_promessa(t), t)

    def test_offerta_sparisce(self):
        t = "Divertitevi! Vuoi che tenga d'occhio i consumi?"
        self.assertEqual(passa(t).strip(), "Divertitevi!")

    def test_promessa_corretta(self):
        self.assertEqual(passa("Va bene. Ti avviso se cambia qualcosa."), "Va bene. \n\n" + ONESTA)
        self.assertEqual(passa("Certo, tengo d'occhio tutto io!"), ONESTA)

    def test_sentinella_resta_ma_si_precisa(self):
        for t in ("Mi metto subito in modalità \"sentinella\".", "Io resto qui, vigile e pronta a tutto.", "Per ora tutto tranquillo, ma io resto qui con gli occhi (digitali) ben aperti.",
                  "Sono qui, sempre pronta a scattare non appena succede qualcosa."):
            self.assertEqual(passa(t), t + "\n\n" + ONESTA, t)
        for t in ("Non sono in modalità sentinella.", "Tieni gli occhi aperti stasera!", "Io resto qui, vigile, ma guardo la casa solo quando mi scrivi.",
                  "È passato un vigile.", "Sono qui, goditi la serata!"):
            self.assertEqual(passa(t), t, t)

    def test_testo_normale_identico(self):
        t = "Ciao!\n\n- Soggiorno: 19.0 °C\n- Consumo 1.26 kW\n\nTutto bene? Sì… **ottimo**."
        for n in (1, 2, 7, 500):
            self.assertEqual(passa(t, n), t)

    def test_storia(self):
        self.assertEqual(senza_promesse("Bello! Volete che tenga d'occhio i consumi?"), "Bello!")


if __name__ == "__main__":
    unittest.main()
