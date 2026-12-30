#!/usr/bin/env python3
"""La carta della casa nel contesto: solo alla famiglia, nella parte fissa, e senza di lei tutto resta com'era."""
import os, tempfile, unittest
from unittest import mock
import euri_service as e


class Carta(unittest.TestCase):
    def test_nella_parte_fissa_e_non_altrove(self):
        m = e.componi_messaggi([], "ciao", "x", None, None, 1000, carta="- Cantina: Acquario")
        self.assertTrue(m[0]["content"].startswith(e.EURI_SYSTEM) and m[0]["content"].endswith("- Cantina: Acquario"))
        self.assertFalse(any("Cantina" in x["content"] for x in m[1:]))
        self.assertEqual(m[1:], e.componi_messaggi([], "ciao", "x", None, None, 1000)[1:])

    def test_senza_carta_niente_cambia(self):
        self.assertEqual(e.componi_messaggi([], "ciao", "", None, None, 1000)[0]["content"], e.EURI_SYSTEM)

    def test_lettura(self):
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "carta.md")
            with mock.patch.dict(os.environ, {"EURI_CARTA": f}):
                self.assertIsNone(e.carta_casa("adult"))                    # manca il file: si risponde senza
                with open(f, "w", encoding="utf-8") as x: x.write("# Carta\n\n- Cantina\n")
                self.assertEqual(e.carta_casa("adult"), "- Cantina")
                self.assertIsNone(e.carta_casa("guest"))                    # agli ospiti mai
                with open(f, "wb") as x: x.write(b"\xff\xfe\xff")
                self.assertIsNone(e.carta_casa("adult"))
            with mock.patch.dict(os.environ): os.environ.pop("EURI_CARTA", None); self.assertIsNone(e.carta_casa("adult"))

    def test_mai_a_meta(self):
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "carta.md")
            for n, c_e in ((5999, True), (6000, True), (6001, False)):
                with open(f, "w", encoding="utf-8") as x: x.write("# Carta\n" + "è" * (n - 8 - 10) + "\nSENTINELL"[:10])
                with mock.patch.dict(os.environ, {"EURI_CARTA": f}), mock.patch("sys.stderr"):
                    t = e.carta_casa("adult")
                    self.assertEqual(bool(t and t.endswith("SENTINELL")), c_e); self.assertTrue(c_e or t is None)

    def test_solo_livelli_della_famiglia(self):
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "carta.md")
            with open(f, "w") as x: x.write("- Cantina")
            with mock.patch.dict(os.environ, {"EURI_CARTA": f}):
                self.assertEqual([bool(e.carta_casa(x)) for x in ("admin", "adult", "limited", "guest", "nuovo", None, "")], [True] * 3 + [False] * 4)


if __name__ == "__main__":
    unittest.main()
