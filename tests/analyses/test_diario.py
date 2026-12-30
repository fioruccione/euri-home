"""Diario di casa: solo fatti veri, con la loro data; quando i dati mancano si dice che mancano."""
import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from euri_core.ports import FrozenClock
from euri_core.precedence import Change
from euri_core.scope import Scope
from euri_home.analyses import diario as di
from euri_home.catalog import load_catalog
from euri_home.store_series import HourlyRow, SeriesStore
from euri_home.store_sqlite import SQLiteMemoryStore

HOME, ROME, D = Scope("home"), ZoneInfo("Europe/Rome"), dt.date
ORA = dt.datetime(2026, 12, 27, 18, 0, tzinfo=ROME).timestamp()
GAS, EST = "sensor.gas_stimato", "sensor.temperatura_esterna_meteo"
ANTI, BELL, FINE = "automation.anti_distacco_contatore", "automation.campanello_hanno_suonato", "automation.avviso_fine_lavaggio"


def ts(g, h=0, m=0):
    return dt.datetime(g.year, g.month, g.day, h, m, tzinfo=ROME).timestamp()


@pytest.fixture
def ctx(tmp_path):
    st = SQLiteMemoryStore.open(tmp_path, HOME, create=True, clock=FrozenClock(ORA, step=1.0))
    s = SeriesStore(st)
    giorni = [D(2026, 11, 25) + dt.timedelta(days=i) for i in range(32)]
    gas = {g: 4.8 for g in giorni} | {D(2026, 12, 24): 12.0}
    s.ingest_batch(stream="hourly", entity_id=GAS, until_ts=ORA, scope=HOME, unit="m³",
                   hourly=[HourlyRow(start_ts=ts(g, h), change=v / 24) for g, v in gas.items() for h in range(24)])
    s.ingest_batch(stream="hourly", entity_id=EST, until_ts=ORA, scope=HOME, unit="°C", hourly=[
        HourlyRow(start_ts=ts(g, h), mean=5.0, min=-1.5 if (g, h) == (D(2026, 12, 8), 5) else 3.0, max=9.0) for g in giorni for h in range(24)])
    ev = [(ANTI, D(2026, 12, 9), h, m, "avviata: x") for h, m in ((7, 18), (19, 16), (19, 20))] + [
        (ANTI, D(2026, 12, 26), 12, 58, "avviata: x"), (BELL, D(2026, 12, 26), 10, 5, "avviata: x"), (BELL, D(2026, 12, 27), 11, 0, "avviata: x"),
        (FINE, D(2026, 12, 26), 9, 0, "avviata: state of sensor.x_time_remaining"),
        (FINE, D(2026, 12, 26), 15, 0, "avviata: state of binary_sensor.garage_washing_machine_status")]
    s.ingest_batch(stream="logbook", entity_id="*", until_ts=ts(D(2026, 12, 27), 15, 30), scope=HOME, changes=[
        ("e%d" % i, Change(e, ts(g, h, m), "automazione", w), None) for i, (e, g, h, m, w) in enumerate(ev)])
    yield s, load_catalog("config/sensors.esempio.yaml")
    st.close()


def chiedi(ctx, testo, prima=()):
    r = di.riconosci(testo, ORA, prima=prima)
    assert r is not None, testo
    d = di.esegui(*ctx, HOME, r, ORA)
    return d, di.rendi(d)


def test_fatto_notevole_con_data_e_valore_tipico(ctx):
    d, t = chiedi(ctx, "cos'è successo di particolare a dicembre?")
    gas = [f for f in d["fatti"] if f["voce"] == "gas"]
    assert [f["giorno"] for f in gas] == ["2026-12-24"]
    assert "giovedì 24 dicembre: gas (stima) 12,0 m³, il valore più alto" in t and "valore tipico era 4,8" in t
    assert "minima più bassa: martedì 8 dicembre con -1,5 °C" in t


def test_giornata_normale(ctx):
    d, t = chiedi(ctx, "cos'è successo il 20 dicembre?")
    assert d["fatti"] == [] and "niente è uscito dal solito" in t


def test_senza_dati_non_si_dice_che_era_normale(ctx):
    d, t = chiedi(ctx, "cos'è successo in casa a ottobre?")
    assert d["nessun_dato"] and "NON c'è nessun dato" in t and "uscito dal solito" not in t


def test_evento_non_ancora_registrato(ctx):
    _, t = chiedi(ctx, "cos'è successo in casa a novembre?")
    assert "campanello suonato: non si sa, è registrato solo dal 26 dicembre" in t


def test_eventi_contati_e_oggi_a_parte(ctx):
    d, t = chiedi(ctx, "quante volte ha suonato il campanello questa settimana?")
    assert d["eventi"][0]["n"] == 2 and d["oggi"] == "15:30" and "domenica 27 dicembre alle 11:00" in t and "fino alle 15:30" in t
    d, t = chiedi(ctx, "ha suonato qualcuno ieri?")
    assert d["eventi"][0]["n"] == 1 and d["oggi"] is None and "27 dicembre" not in t


def test_lavatrice_e_lavastoviglie_non_si_confondono(ctx):
    d, t = chiedi(ctx, "quante lavatrici abbiamo fatto ieri?")
    assert [e["chiave"] for e in d["eventi"]] == ["lavatrice"] and "15:00" in t and "09:00" not in t


def test_evento_frequente_non_copre_il_resto(ctx):
    d, _ = chiedi(ctx, "cos'è successo di particolare a dicembre?")
    assert [f["giorno"] for f in d["fatti"] if f["voce"] == "anti_distacco"] == ["2026-12-09"]


def test_blackout_non_si_afferma_ne_si_esclude(ctx):
    _, t = chiedi(ctx, "c'è stato un blackout a dicembre?")
    assert "NON sono registrate in modo affidabile" in t


def test_seguito(ctx):
    prima = ("cos'è successo a dicembre?",)
    assert di.riconosci("e a novembre?", ORA, prima=prima).da == D(2026, 11, 1)
    assert di.riconosci("e a novembre?", ORA) is None
    assert di.riconosci("e quanto gas ieri?", ORA, prima=prima) is None


@pytest.mark.parametrize("t", ["cosa è successo nel film ieri?", "cos'è successo a tuo fratello?", "la lavatrice ha finito?", "quanto gas abbiamo consumato ieri?",
                               "ieri è suonato il campanello mentre mangiavamo", "qual è la camera più fredda?", "cosa è successo stanotte?", "buongiorno", ""])
def test_altre_frasi_non_sono_il_diario(t):
    assert di.riconosci(t, ORA) is None


def test_quante_volte_da_solo_il_totale_e_poi_gli_orari(ctx):
    q = "quante volte ha suonato il campanello questa settimana?"
    _, t = chiedi(ctx, q)
    assert "TOTALE campanello suonato: 2" in t and "10:05" not in t
    _, t = chiedi(ctx, "sì, dimmi quando", prima=(q,))
    assert "10:05" in t and "11:00" in t and "chiede QUANDO è successo: campanello suonato" in t
    assert di.riconosci("sì, dimmi quando", ORA) is None
    assert di.riconosci("quando torna Anna?", ORA, prima=(q,)) is None


def test_perche_da_i_numeri_del_giorno_e_non_una_causa(ctx):
    d, t = chiedi(ctx, "secondo te perché il 24 dicembre il gas è salito?")
    assert d["tema"] == "perche" and "gas (stima): 12,0 m³ (il giorno prima 4,8 m³)" in t
    assert "causa NON è registrata" in t and "fornelli" in t
    assert di.riconosci("perché il cielo è blu?", ORA) is None
    r = di.riconosci("come mai ieri abbiamo consumato tanta corrente?", ORA)
    assert (r.tema, r.da, r.a) == ("perche", D(2026, 12, 26), D(2026, 12, 26))
    assert di.riconosci("perché ieri eri triste?", ORA) is None


def test_verifica_vede_anche_i_conteggi_senza_unita():
    b = "- TOTALE avvisi: 27 (già contato). L'ultima volta: domenica 27 dicembre alle 14:46 (registrato solo dall'8 dicembre)."
    assert [x[1] for x in di.verifica("Ne abbiamo contate 36 in tutto dicembre, dall'8 dicembre.", b)] == ["sconosciuto"]
    assert [x[1] for x in di.verifica("Sono 27 avvisi, l'ultimo alle 14:46.", b)] == ["corretto", "corretto"]


def test_verifica():
    b = "- giovedì 24 dicembre: gas (stima) 9,0 m³.\n- sabato 26 dicembre: consumo elettrico della casa 29,1 kWh."
    assert [x[1] for x in di.verifica("Il 24 dicembre 9,0 m³ di gas. Il 24 dicembre 29,1 kWh. Poi 7 kWh.", b)] == ["corretto", "giorno_errato", "sconosciuto"]
