#!/usr/bin/env python3
"""Filtro anti-ripetizione dell'adattatore (stdlib, anche Python 3.8)."""
import random, unittest
from euri_lfm_server import Filtro
A = "Ciao! Sono Euri, il tuo assistente di casa locale. Leggo lo stato della casa.\n- Luci > 3\n- Temperature: 18,5 °C\nDimmi pure cosa ti serve."

def passa(testo, seme):
    r, f, out = random.Random(seme), Filtro(), ""
    while testo and not f.finito:
        k = r.randint(1, 9); out += f.dai(testo[:k]); testo = testo[k:]
    return out + f.resto()

class T(unittest.TestCase):
    def test_testo_normale_intatto(self):
        for t in (A, "Sì.", "", "a > b", "x" * 30, A + " Ciao! Sono contenta. >", A + "\n</thi"):
            for s in range(30): self.assertEqual(passa(t, s), t)
    def test_ripetizione_e_think(self):
        for s in range(30):
            self.assertEqual(passa(A + ">>" + A + ">>" + A, s), A)
            self.assertEqual(passa(A + "\n</think>\n\n" + A, s), A)
            self.assertEqual(passa("</think>\n\n" + A, s), A)

if __name__ == "__main__": unittest.main()
