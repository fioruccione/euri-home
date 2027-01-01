"""Una casa diversa da quella per cui Euri e' nata: altre unita', sensori collegati per sbaglio, impianti che non ci sono."""
import unittest
from datetime import datetime
from unittest import mock

import catalogo
import ha_read
import unita


def e(eid, stato, u=None, **a):
    return {"entity_id": eid, "state": str(stato), "attributes": dict(a, **({"unit_of_measurement": u} if u else {}))}


def energia(rete=None, fv=None, assenti=()):
    st = {x["entity_id"]: x for x in (rete, fv) if x}
    with mock.patch.object(ha_read, "ASSENTI", frozenset(assenti)):
        return ha_read.blocco_energia(st)


R, F = ha_read.E_RETE, ha_read.E_FV


class T(unittest.TestCase):
    def test_unita(self):
        self.assertEqual([unita.watt(2, u) for u in ("W", "kW", None, "kWh", "%")], [2, 2000, 2, None, None])
        self.assertAlmostEqual(unita.misura("temperatura", 68, "°F"), 20)
        self.assertIsNone(unita.misura("temperatura", 20, "%"))

    def test_contatore_al_posto_della_potenza(self):
        t = energia(e(R, 2, "kWh"), e(F, 500, "W"))
        self.assertIn("sensore sbagliato nella configurazione, misura kWh", t); self.assertNotIn("totale della casa", t)
        self.assertIn("Consumo totale della casa adesso (pannelli + rete): 2500 W", energia(e(R, 2, "kW"), e(F, 500, "W")))

    def test_sensore_spento_non_e_un_errore_di_configurazione(self):
        self.assertIn("Rete elettrica: non disponibile", energia(e(R, "unavailable", "W"), e(F, 500, "W")))

    def test_senza_fotovoltaico(self):
        t = energia(e(R, 800, "W"), assenti=["fotovoltaico"])
        self.assertIn("Consumo totale della casa adesso, tutto prelevato dalla rete: 800 W", t); self.assertNotIn("fotovoltaic", t)
        t = energia(e(R, -800, "W"), assenti=["fotovoltaico"])
        self.assertIn("verso del sensore", t); self.assertNotIn("totale", t)
        # non dichiarato: il dato manca, e il totale non si inventa
        t = energia(e(R, 800, "W")); self.assertIn("fotovoltaici di casa: non disponibile", t); self.assertNotIn("totale della casa", t)

    def test_oggetti_in_altre_unita(self):
        l = catalogo.Lettore([e("sensor.t", 68, "°F"), e("sensor.p", 2, "kWh"), e("sensor.k", "1.5", "kW")], datetime.now().astimezone())
        v = lambda i, tipo: l.voce({"nome": "x", "entita": i, "tipo": tipo})
        self.assertEqual(v("sensor.t", "temperatura"), "x: 20,0 °C")
        self.assertEqual(v("sensor.p", "potenza"), "x: dato non utilizzabile, il sensore misura in kWh")
        self.assertEqual(v("sensor.k", "potenza"), "x: 1500 W")

    def test_insieme(self):
        self.assertEqual(catalogo.insieme([e("light.a", "on")]), [])
        self.assertEqual(catalogo.insieme([e("sensor.a", "unavailable", device_class="gas"), e("sensor.b", 3, device_class="temperature")]), ["temperature"])
        self.assertEqual(catalogo.insieme([e("climate.a", "heat"), e("sensor.g", 3, device_class="gas"), e("sensor.p", 3, device_class="power")]),
                         ["temperature", "riscaldamento", "energia elettrica", "gas"])


if __name__ == "__main__":
    unittest.main()
