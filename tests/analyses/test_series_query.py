"""Interrogazione temporale deterministica (strumento comune): aggregati esatti su dati
seminati, distinzione misura/deduzione, copertura, fasce orarie, e riconoscimento percorso A.
"""
from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from euri_core.ports import FrozenClock
from euri_core.scope import Scope
from euri_home.analyses import series_query as sq
from euri_home.catalog import load_catalog
from euri_home.store_series import HourlyRow, SeriesStore
from euri_home.store_sqlite import SQLiteMemoryStore

HOME = Scope("home")
ROME = ZoneInfo("Europe/Rome")
DAY0 = dt.datetime(2026, 1, 5, 0, 0, tzinfo=ROME)       # inverno, CET, nessun cambio d'ora


def H(k):
    return (DAY0 + dt.timedelta(hours=k)).timestamp()


CUCINA = "sensor.cucina_indoor_outdoor_thermo_hygrometer_ee80_temperatura"
SOGG = "climate.soggiorno_termostato_piano_terra"
MATRI = "climate.valvola_camera_matrimoniale"


@pytest.fixture
def ctx(tmp_path):
    st = SQLiteMemoryStore.open(tmp_path, HOME, create=True, clock=FrozenClock(H(-10), step=1.0))
    series = SeriesStore(st)
    cat = load_catalog("config/sensors.esempio.yaml")
    # cucina: 24 medie orarie note
    means = [16] * 6 + [18] * 6 + [20] * 6 + [19] * 6
    series.ingest_batch(stream="hourly", entity_id=CUCINA, until_ts=H(24), scope=HOME, unit="°C",
                        hourly=[HourlyRow(start_ts=H(k), mean=float(m), min=float(m), max=float(m))
                                for k, m in enumerate(means)])
    # soggiorno: setpoint 20 -> 21 a metà giornata; temp testa 22 (sopra); hvac heating 6..10
    series.ingest_batch(stream="attr", entity_id=SOGG, until_ts=H(24), scope=HOME, attrs=[
        (H(-1), "temperature", "20.0"), (H(12), "temperature", "21.0"),
        (H(-1), "current_temperature", "22.0"),
        (H(-1), "hvac_action", "idle"), (H(6), "hvac_action", "heating"),
        (H(10), "hvac_action", "idle")])
    # valvola matrimoniale: setpoint 21 costante; temp 19 (0..11) poi 22 (12..23) -> chiamata stimata
    series.ingest_batch(stream="attr", entity_id=MATRI, until_ts=H(24), scope=HOME, attrs=[
        (H(-1), "temperature", "21.0"), (H(-1), "current_temperature", "19.0"),
        (H(12), "current_temperature", "22.0")])
    yield series, cat
    st.close()


def test_temperatura_aggregati_e_fasce(ctx):
    series, cat = ctx
    req = sq.RichiestaSerie("temperatura", ("cucina",), H(0), H(24), fasce=True)
    res = sq.esegui(series, cat, HOME, req)
    z = res["risultati"][0]
    assert z["minimo"]["valore"] == 16 and z["massimo"]["valore"] == 20
    assert abs(z["media"]["valore"] - (16 * 6 + 18 * 6 + 20 * 6 + 19 * 6) / 24) < 1e-6
    assert z["copertura"] == 1.0 and z["copertura_ore"] == 24
    assert z["media"]["natura"] == "misura"                      # sensore = misura
    assert z["provenienza"] == "sensore ambiente"                # cucina: sensore vero
    assert z["fasce"]["notte"]["media"] == 16 and z["fasce"]["pomeriggio"]["media"] == 20
    assert z["fasce"]["mattina"]["media"] == 18 and z["fasce"]["sera"]["media"] == 19


def test_riscaldamento_soggiorno_misura_hvac(ctx):
    series, cat = ctx
    req = sq.RichiestaSerie("riscaldamento", ("soggiorno",), H(0), H(24), fasce=True)
    z = sq.esegui(series, cat, HOME, req)["risultati"][0]
    assert z["disponibile"]
    # setpoint medio pesato: 12h a 20 + 12h a 21 = 20.5 ; un cambio
    assert abs(z["setpoint_medio"]["valore"] - 20.5) < 1e-6
    assert z["setpoint_medio"]["natura"] == "misura" and z["cambi_setpoint"] == 1
    # temp testa 22 sempre sopra il setpoint -> 24 ore sopra (deduzione)
    assert z["superamento_target"]["ore_sopra"]["valore"] == 24.0
    assert z["superamento_target"]["ore_sopra"]["natura"] == "deduzione"
    # richiesta di calore MISURATA da hvac_action: heating per 4 ore (6->10)
    assert z["richiesta_calore"]["nome"] == "ore_richiesta_calore"
    assert z["richiesta_calore"]["natura"] == "misura"
    assert abs(z["richiesta_calore"]["valore"] - 4.0) < 1e-6
    assert "non concludere" in z["avvertenza"].lower()          # niente giudizio "inutile"


def test_riscaldamento_valvola_richiesta_dedotta(ctx):
    series, cat = ctx
    req = sq.RichiestaSerie("riscaldamento", ("camera_matrimoniale",), H(0), H(24))
    z = sq.esegui(series, cat, HOME, req)["risultati"][0]
    # niente hvac_action sulla valvola -> richiesta di calore STIMATA (deduzione)
    assert z["richiesta_calore"]["nome"] == "ore_richiesta_calore_stimata"
    assert z["richiesta_calore"]["natura"] == "deduzione"
    # temp 19 < setpoint 21 per 12 ore -> 12 ore di chiamata stimata
    assert abs(z["richiesta_calore"]["valore"] - 12.0) < 1e-6
    # distinzione esplicita: la temperatura è quella della testa valvola, non ambiente
    assert "valvola" in z["temperatura"]["provenienza"].lower()


def test_copertura_parziale(ctx):
    series, cat = ctx
    # finestra di 2 giorni ma dati solo nel primo -> copertura ~0.5
    req = sq.RichiestaSerie("temperatura", ("cucina",), H(0), H(48))
    z = sq.esegui(series, cat, HOME, req)["risultati"][0]
    assert z["copertura_ore"] == 24 and z["ore_attese"] == 48
    assert 0.49 < z["copertura"] < 0.51
    assert z["media"]["calcolo"] in ("parziale", "insufficiente")   # copertura non completa


def test_conteggi_orari_non_gonfiati(ctx):
    """current_temperature con molti cambi infra-orari non deve generare più campioni delle
    ore della finestra (bug trovato sui dati reali: 295 confronti su 168 ore)."""
    series, cat = ctx
    # 200 cambi fitti di current_temperature sul termostato, tutti dentro le 24 ore
    fitti = [(H(0) + i * 120.0, "current_temperature", "%.1f" % (19 + (i % 3)))
             for i in range(200)]
    series.ingest_batch(stream="attr", entity_id=SOGG, until_ts=H(24), scope=HOME, attrs=fitti)
    req = sq.RichiestaSerie("riscaldamento", ("soggiorno",), H(0), H(24), fasce=True)
    z = sq.esegui(series, cat, HOME, req)["risultati"][0]
    st = z["superamento_target"]
    assert st["confronti"] <= 24                       # mai più delle ore della finestra
    assert st["ore_sopra"]["valore"] + st["ore_sotto"]["valore"] <= 24


def test_hvac_assente_non_e_misura_zero(ctx, tmp_path):
    """Se hvac_action è dichiarato nel catalogo ma NON registrato, non si deve dichiarare
    '0 ore [misura]': è una deduzione (chiamata stimata), e va detto che la misura manca."""
    d = tmp_path / "db2"
    d.mkdir()
    st = SQLiteMemoryStore.open(d, HOME, create=True, clock=FrozenClock(H(-10), step=1.0))
    series = SeriesStore(st)
    cat = load_catalog("config/sensors.esempio.yaml")
    # setpoint 20; temp 18 (sotto) per tutte le 24 ore; NESSUN hvac_action
    series.ingest_batch(stream="attr", entity_id=SOGG, until_ts=H(24), scope=HOME, attrs=[
        (H(-1), "temperature", "20.0"), (H(-1), "current_temperature", "18.0")])
    z = sq.esegui(series, cat, HOME,
                  sq.RichiestaSerie("riscaldamento", ("soggiorno",), H(0), H(24)))["risultati"][0]
    assert z["richiesta_calore"]["nome"] == "ore_richiesta_calore_stimata"
    assert z["richiesta_calore"]["natura"] == "deduzione"
    assert "non registrato" in z["richiesta_calore"]["metodo"].lower()
    assert abs(z["richiesta_calore"]["valore"] - 24.0) < 1e-6    # 24 ore sotto il setpoint
    st.close()


def test_riconoscimento_percorso_A():
    now = H(24)
    r = sq.riconosci("che temperatura c'è stata nelle camere negli ultimi 7 giorni", now)
    assert r and r.metrica == "temperatura"
    assert set(r.zone) == {"camera_matrimoniale", "camera_saverio"}
    assert abs((r.a - r.da) - 7 * 86400) < 1
    r2 = sq.riconosci("com'è andato il riscaldamento in soggiorno ieri, per fasce orarie", now)
    assert r2 and r2.metrica == "riscaldamento" and r2.zone == ("soggiorno",) and r2.fasce
    r3 = sq.riconosci("quanti gradi in cucina nell'ultima settimana", now)
    assert r3 and r3.metrica == "temperatura" and r3.zone == ("cucina",)
    assert sq.riconosci("ciao Euri, come stai?", now) is None
    assert sq.riconosci("accendi la luce", now) is None


def test_valore_in_vigore_come_scorrendo_i_segmenti():
    segs = sq._segmenti([(5.0, 1), (10.0, 2), (12.0, None), (20.0, 3)], 7.0, 30.0)
    lento = lambda ts: next((v for a, b, v in segs if a <= ts < b), None)
    assert [sq._valore_a(segs)(x / 2) for x in range(0, 70)] == [lento(x / 2) for x in range(0, 70)]


def test_periodo_senza_letture_non_inventa_valori(ctx):
    """"a novembre", quando l'archivio comincia dopo: nessun numero, e il periodo scritto e' quello chiesto."""
    from euri_home import mem_service as m
    series, cat = ctx
    for frase in ("com'è andato il riscaldamento in soggiorno a novembre?", "che temperatura c'era in cucina nell'ultima settimana?"):
        ora = H(24) if "novembre" in frase else H(-400)
        r = sq.riconosci(frase, ora); d = sq.esegui(series, cat, HOME, r); b = m._rendi_blocco(d)
        assert "°C [misura]" not in b.replace("n.d.°C [misura]", ""), b
        if "novembre" in frase:
            assert "dal 01/11/2025 00:00 al 01/12/2025 00:00 (30 giorni)" in b
            assert "nessuna lettura registrata in questo periodo); le letture cominciano dal 04/01/2026" in b
            assert "0 ore" not in b and "0 volte" not in b          # zero letture non e' zero ore di riscaldamento


def test_un_periodo_coperto_a_meta_dice_da_quando(ctx):
    from euri_home import mem_service as m
    series, cat = ctx
    b = m._rendi_blocco(sq.esegui(series, cat, HOME, sq.riconosci("com'è andato il riscaldamento in soggiorno a gennaio?", H(23))))
    assert "soggiorno: le letture cominciano dal 04/01/2026, prima non si sa: dillo" in b and "Media 22,0" in b
    b = m._rendi_blocco(sq.esegui(series, cat, HOME, sq.RichiestaSerie("riscaldamento", ("soggiorno",), H(0), H(24))))
    assert "cominciano" not in b


def test_il_blocco_distingue_i_giorni_interi_da_oggi(ctx):
    from euri_home import mem_service as m
    series, cat = ctx
    b = m._rendi_blocco(sq.esegui(series, cat, HOME, sq.riconosci("che temperatura c'era in cucina negli ultimi 7 giorni?", H(15))))
    assert "(7 giorni interi più la giornata in corso)" in b


def test_un_solo_stato_del_termostato_non_e_una_misura(ctx):
    """Caso vero: hvac_action scritto una volta e poi piu' nulla, con ore sotto il setpoint: non sono "0 ore [misura]"."""
    from euri_home import mem_service as m
    series, cat = ctx
    series.ingest_batch(stream="attr", entity_id=SOGG, until_ts=H(72), scope=HOME, attrs=[
        (H(48), "temperature", "20.0"), (H(48), "current_temperature", "18.0"), (H(49), "hvac_action", "idle")])
    d = sq.esegui(series, cat, HOME, sq.RichiestaSerie("riscaldamento", ("soggiorno",), H(48), H(72)))
    assert d["risultati"][0]["richiesta_calore"]["natura"] == "deduzione" and d["risultati"][0]["richiesta_calore"]["valore"] == 24
    assert "0,0 ore" not in m._rendi_blocco(d)
