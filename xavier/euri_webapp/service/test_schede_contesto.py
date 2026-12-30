"""Le schede dell'impianto nel contesto: accanto al messaggio, mai nella persona e mai in mezzo a un'analisi storica."""
import unittest

import euri_service as e

SCHEDA = "- Anti-distacco (letto dalla configurazione): e' un'automazione"


def ultimo(serie=None, schede=SCHEDA, oggetti=None):
    m = e.componi_messaggi([], "come funziona l'anti-distacco?", "Meteo: sereno", None, serie or {}, 1000.0, oggetti, schede)
    return m[0]["content"], m[-2]["content"]


class SchedeNelContesto(unittest.TestCase):
    def test_accanto_al_messaggio_e_persona_intatta(self):
        persona, adesso = ultimo()
        self.assertEqual(persona, e.EURI_SYSTEM); self.assertIn("COM'E' FATTA QUESTA CASA", adesso); self.assertIn(SCHEDA, adesso)

    def test_senza_schede_nessuna_traccia(self):
        self.assertNotIn("COM'E' FATTA", ultimo(schede=None)[1])

    def test_scadute_sotto_il_loro_titolo(self):
        a = e.componi_messaggi([], "come funziona?", "Meteo: sereno", None, {}, 1000.0, None, None, "- Anti-distacco: cambiato")[-2]["content"]
        self.assertIn("CONOSCENZA SOSPESA", a); self.assertNotIn(e.TITOLO_SCHEDE, a)

    def test_provenienza_contata_dal_codice(self):
        o = {"nomi": ["Anti-distacco"], "parole": ["anti ?-?distacco"], "fonti": "- Anti-distacco: dalla configurazione"}
        vuoti = {"verbatim": [], "fatti": [], "chiede_ricordo": True}
        a = e.provenienza(o, vuoti, []); self.assertIn("messaggi di chi scrive trovati nessuno", a); self.assertIn("dalla configurazione", a); self.assertNotIn("ospiti", a)
        self.assertIn("ospiti non vengono conservate", e.provenienza(o, None, [], True)); self.assertIn("non ha risposto", e.provenienza(o, None, []))
        v = dict(vuoti, verbatim=[{"chi": "Prova", "testo": "l'anti-distacco l'ho fatto io"}, {"chi": "Euri", "testo": "L'anti-distacco?"}, {"chi": "Prova", "testo": "ho sonno"}])
        self.assertIn("trovati 1, risposte di Euri trovate 1", e.provenienza(o, v, []))
        self.assertIn("trovati 1, risposte di Euri trovate nessuna", e.provenienza(o, vuoti, [{"role": "user", "content": "parliamo dell'anti-distacco"}]))
        h = [{"role": r, "content": "l'anti-distacco", "testimone": False} for r in ("user", "assistant")]     # una domanda di prima non e' un racconto
        self.assertIn("trovati nessuno, risposte di Euri trovate nessuna", e.provenienza(o, vuoti, h))
        self.assertIsNone(e.provenienza({}, vuoti, []))
        m = lambda r, f: e.componi_messaggi([], "cosa ti avevo detto dell'anti-distacco?", "x", r, {}, 1000.0, fonti=f)[-2]["content"]
        self.assertIn(a, m(vuoti, a)); self.assertNotIn(e.GUIDA_SENZA_RICORDO, m(vuoti, a)); self.assertIn(e.GUIDA_SENZA_RICORDO, m(vuoti, None))

    def test_conclusione_su_che_cosa_si_e_detto(self):
        o = {"nomi": ["Anti-distacco"], "parole": ["anti ?-?distacco"], "fonti": "- x"}
        vuoti = {"verbatim": [], "fatti": [], "chiede_ricordo": True}
        self.assertIn("Non risulta che chi scrive ne abbia parlato", e.provenienza(o, vuoti, []))
        for a in (e.provenienza(o, None, [], True), e.provenienza(o, None, [])):          # ospite, o memoria muta: assenza non e' prova
            self.assertIn("ne' confermare ne' escludere", a); self.assertNotIn("Non risulta", a)
        v = dict(vuoti, verbatim=[{"chi": "Prova", "testo": "l'anti-distacco l'ho fatto io"}])
        self.assertIn("vale solo cio' che si legge nei suoi messaggi", e.provenienza(o, v, []))
        self.assertIn("Non risulta", e.provenienza(o, dict(vuoti, verbatim=[{"chi": "Euri", "testo": "L'anti-distacco?"}]), []))   # l'ha detto Euri, non chi scrive

    def test_la_sospensione_dice_da_dove_arriva(self):
        self.assertIn("controllo automatico della configurazione", e.TITOLO_SCADUTE)

    def test_non_dentro_un_analisi(self):
        self.assertNotIn("COM'E' FATTA", ultimo({"blocco": "DATI STORICI: x", "metrica": "diario"})[1])

    def test_ragionando_niente_guida_da_due_frasi(self):
        self.assertIn(e.GUIDA_OGGETTI, ultimo(oggetti="- Lavatrice: spenta")[1])
        a = ultimo({"richiesta": "ragionamento"}, oggetti="- Lavatrice: spenta")[1]
        self.assertIn("- Lavatrice: spenta", a); self.assertNotIn(e.GUIDA_OGGETTI, a)


if __name__ == "__main__":
    unittest.main()
