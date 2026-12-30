import unittest

import ha_read
from ha_read import blocco_energia


def e(eid, v, u="W", nome=None):
    return {"entity_id": eid, "state": str(v), "attributes": {"device_class": "power", "unit_of_measurement": u, "friendly_name": nome or eid}}


def casa(fv=1293.54, rete=795.67, prese=2.044, luci=45, *altri):
    v = [e("sensor.produzione_fotovoltaico_channel_1_potenza", fv, nome="Channel 1 Potenza"),
         e("sensor.produzione_fotovoltaico_channel_2_potenza", 0.0, nome="Channel 2 Potenza"),
         e("sensor.contatore_rete_channel_1_potenza", rete, nome="Channel 1 Potenza"),
         e("sensor.contatore_linea_prese_potenza_di_fase_a", prese, "kW", "contatore linea prese Potenza di fase A"),
         e("sensor.potenza_prese_filtrata", prese, "kW", "Potenza prese filtrata"),
         e("sensor.potenza_linea_luci", luci, nome="Potenza linea luci"),
         e("sensor.climatizzatore_potenza_reale", 745, nome="Climatizzatore  Climatizzatore potenza reale"),
         e("sensor.cucina_climatizzatore_potenza", 745, nome="Climatizzatore  Potenza"),
         e("sensor.garage_stazione_a_photovoltaics_input_power", 202, nome="Stazione A Photovoltaics Input Power"), *altri]
    return blocco_energia({x["entity_id"]: x for x in v})


class Riassunto(unittest.TestCase):
    def test_senza_voci_inutili(self):
        def x(i, s, n, **a): return {"entity_id": i, "state": s, "attributes": dict(a, friendly_name=n)}
        vero, ha_read.get_config = ha_read.get_config, lambda: (200, {})
        try:
            t = ha_read.snapshot_casa([x("weather.a", "cloudy", "Met.no (43.3077, 12.3439)", temperature=7.9),
                                       x("weather.b", "sunny", "Casa", temperature=10.3),
                                       x("switch.a", "on", "Sala Audio"), x("switch.b", "on", "Luce cucina")])
        finally:
            ha_read.get_config = vero
        self.assertIn("Meteo: Casa: sunny, 10.3", t); self.assertNotIn("Met.no", t)
        self.assertIn("accesi: Luce cucina", t); self.assertNotIn("Sala Audio", t)


class Energia(unittest.TestCase):
    def test_nomi_e_totale(self):
        t = casa()
        self.assertIn("pannelli fotovoltaici di casa: 1294 W", t)
        self.assertIn("si PRELEVANO 796 W", t)
        self.assertIn("Consumo totale della casa adesso (pannelli + rete): 2089 W", t)
        self.assertIn("linea prese 2044 W, linea luci 45 W", t)
        self.assertNotIn("Channel", t)
        self.assertNotIn("filtrata", t)
        self.assertEqual(t.count("limatizzatore"), 1)
        self.assertIn("separata dall'impianto di casa: ingresso dal suo pannellino 202 W", t)

    def test_immissione(self):
        t = casa(fv=2000, rete=-600)
        self.assertIn("si IMMETTONO 600 W", t); self.assertIn("adesso (pannelli + rete): 1400 W", t)
        self.assertIn("quasi nullo", casa(rete=-12))

    def test_dato_mancante(self):
        t = casa(fv="unavailable")
        self.assertIn("fotovoltaici di casa: non disponibile", t); self.assertNotIn("Consumo totale della casa", t)


if __name__ == "__main__":
    unittest.main()
