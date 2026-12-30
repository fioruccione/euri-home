"""Consumi nel tempo: conti esatti su dati seminati, giorni parziali, confronti, riconoscimento."""
import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from euri_core.ports import FrozenClock
from euri_core.scope import Scope
from euri_home import mem_service as ms
from euri_home.analyses import consumi as cs
from euri_home.catalog import load_catalog
from euri_home.store_series import HourlyRow, SeriesStore
from euri_home.store_sqlite import SQLiteMemoryStore

HOME, ROME = Scope("home"), ZoneInfo("Europe/Rome")
D = dt.date
ORA = dt.datetime(2026, 12, 27, 10, 40, tzinfo=ROME).timestamp()      # domenica
GAS = "sensor.gas_stimato"
RETE = "sensor.contatore_rete_channel_1_energia"
IMM = "sensor.contatore_rete_channel_1_energia_restituita"
FV = "sensor.produzione_fotovoltaico_channel_1_energia"


def ts(g, h=0):
    return dt.datetime(g.year, g.month, g.day, h, tzinfo=ROME).timestamp()


def semina(series, ent, per_giorno, unita, ore=None):
    righe = [HourlyRow(start_ts=ts(g, h), change=v / 24.0) for g, v in per_giorno.items()
             for h in range((ore or {}).get(g, 24))]
    series.ingest_batch(stream="hourly", entity_id=ent, until_ts=ORA, scope=HOME, unit=unita, hourly=righe)


@pytest.fixture
def ctx(tmp_path):
    st = SQLiteMemoryStore.open(tmp_path, HOME, create=True, clock=FrozenClock(ORA, step=1.0))
    s = SeriesStore(st)
    giorni = [D(2026, 12, 13) + dt.timedelta(days=i) for i in range(15)]
    oggi = {giorni[-1]: 9}
    semina(s, GAS, {g: 2.4 if g < D(2026, 12, 20) else 4.8 for g in giorni} | {D(2026, 12, 24): 9.6}, "m³", oggi)
    semina(s, RETE, {g: 24.0 for g in giorni}, "kWh", oggi)
    semina(s, FV, {g: 4.8 for g in giorni}, "kWh", oggi)
    semina(s, IMM, {g: 2.4 for g in giorni}, "kWh", {**oggi, D(2026, 12, 21): 12})
    yield s, load_catalog("config/sensors.esempio.yaml")
    st.close()


def chiedi(ctx, testo):
    r = cs.riconosci(testo, ORA)
    assert r is not None, testo
    d = cs.esegui(*ctx, HOME, r, ORA)
    return d, {v["voce"]: v for v in d["risultati"]}, cs.rendi(d)


def test_la_domanda_vera_sul_gas(ctx):
    d, v, b = chiedi(ctx, "Euri come sta andando il consumo del gas in casa ?")
    g = v["gas"]
    assert set(v) == {"gas"} and g["completo"] and g["n_chiesti"] == 7
    assert g["totale"] == pytest.approx(6 * 4.8 + 9.6)
    assert g["massimo"]["giorno"] == "2026-12-24"
    assert g["prima"]["totale"] == pytest.approx(7 * 2.4)
    assert g["oggi"]["valore"] == pytest.approx(1.8) and g["oggi"]["fino_alle"] == "09:00"
    assert g["oggi"]["media_stesse_ore"] == pytest.approx((6 * 1.8 + 3.6) / 7)
    for x in ("totale: 38,4 m³", "giovedì 24 dicembre 9,6", "21,6 m³ in più (129%)", "STIMA", "51,6 euro"):
        assert x in b, x


def test_consumo_della_casa_solo_con_dati_interi(ctx):
    _, v, b = chiedi(ctx, "Quanto abbiamo consumato di corrente negli ultimi 7 giorni?")
    c = v["casa"]
    assert c["n_interi"] == 6 and not c["completo"]                      # il 21 l'immissione è a metà
    assert c["totale"] == pytest.approx(6 * 26.4)
    assert "consumo elettrico totale della casa, totale: almeno 158,4 kWh" in b
    assert v["rete"]["totale"] == pytest.approx(168.0) and "costo dell'elettricità non è registrato" in b


def test_senza_dati_lo_dice(ctx):
    _, v, b = chiedi(ctx, "quanto gas abbiamo consumato a ottobre?")
    assert v["gas"]["totale"] is None and "nessun dato in archivio" in b and "euro" not in b
    _, v, b = chiedi(ctx, "quanto gas abbiamo usato negli ultimi 14 giorni?")
    assert v["gas"]["completo"] and "nessun confronto possibile" in b
    _, v, b = chiedi(ctx, "quanto gas abbiamo consumato a dicembre?")
    assert not v["gas"]["completo"] and "cominciano da domenica 13 dicembre" in b


def test_periodi():
    casi = {
        "ieri": (D(2026, 12, 26), D(2026, 12, 26), False), "oggi": (D(2026, 12, 27), D(2026, 12, 26), True),
        "l'altro ieri": (D(2026, 12, 25), D(2026, 12, 25), False),
        "la settimana scorsa": (D(2026, 12, 14), D(2026, 12, 20), False),
        "questa settimana": (D(2026, 12, 21), D(2026, 12, 26), True),
        "a novembre": (D(2026, 11, 1), D(2026, 11, 30), False), "a dicembre": (D(2026, 12, 1), D(2026, 12, 26), True),
        "il mese scorso": (D(2026, 11, 1), D(2026, 11, 30), False), "il 24 dicembre": (D(2026, 12, 24),) * 2 + (False,),
        "dal 20 dicembre": (D(2026, 12, 20), D(2026, 12, 26), True), "a natale": (D(2026, 12, 25),) * 2 + (False,),
        "dal 18 dicembre al 20 dicembre": (D(2026, 12, 18), D(2026, 12, 20), False),
        "venerdì": (D(2026, 12, 25),) * 2 + (False,), "negli ultimi tre giorni": (D(2026, 12, 24), D(2026, 12, 26), True),
        "nelle ultime 2 settimane": (D(2026, 12, 13), D(2026, 12, 26), True),
    }
    for t, (da, a, oggi) in casi.items():
        r = cs.riconosci("quanto gas abbiamo consumato %s?" % t, ORA)
        assert r and (r.da, r.a, r.oggi) == (da, a, oggi), (t, r)


@pytest.mark.parametrize("t", [
    "Che consumi abbiamo adesso ?", "cuanto consuma la ps4 ?", "quanto consuma la tv in una settimana?",
    "che produzione abbiamo dai pannelli fotovoltaici", "appena svegliato , cosa sta' consumando di piu ora in casa ?",
    "Ok grazie, comunque si consumo tanta corrente tra tv video proiettore computer", "ieri è venuto il tecnico del gas",
    "quanto abbiamo consumato stanotte di corrente?", "Come va la casa adesso?", "ciao, come va?", "accendi la luce",
    "che temperatura c'è stata nelle camere negli ultimi 7 giorni?", "Sì il canale 1  rappresenta il consumo totale delle linee prese di casa"])
def test_non_e_una_domanda_sui_consumi_nel_tempo(t):
    assert cs.riconosci(t, ORA) is None


def test_commento_con_periodo():
    r = cs.riconosci("ieri abbiamo consumato tantissima corrente", ORA)
    assert r and r.commento
    assert cs.riconosci("come va' in casa oggi ? consumiamo troppo ?", ORA).voci == ("gas", "rete", "fotovoltaico", "immessa")


def test_domande_di_seguito():
    f = lambda t, *prima: cs.riconosci(t, ORA, prima=prima)
    gas7 = "quanto gas abbiamo consumato negli ultimi 7 giorni?"
    ieri = D(2026, 12, 26)
    r = f("e il gas ieri?")
    assert (r.voci, r.da, r.a) == (("gas",), ieri, ieri)
    r = f("e ieri?", gas7)
    assert (r.voci, r.da) == (("gas",), ieri)
    r = f("e i pannelli?", gas7, "e ieri?")
    assert (r.voci, r.da, r.a) == (("fotovoltaico",), ieri, ieri)
    r = f("e la settimana scorsa?", "e com'è andato il consumo di corrente?")
    assert r.voci == ("rete", "fotovoltaico", "immessa") and r.da == D(2026, 12, 14)
    for t, *p in (("e ieri?",), ("e ieri?", "che temperatura c'era in cucina?"), ("e in cucina?", gas7),
                  ("e ieri che film avete visto?", gas7), ("e adesso?", gas7), ("e il gas stanotte?", gas7),
                  ("e ieri che temperatura c'era?", gas7), ("e tu come stai?", gas7), ("e i pannelli?",),
                  ("e quanto consuma la tv?", gas7)):
        assert f(t, *p) is None, t


def test_instradamento(ctx, monkeypatch):
    monkeypatch.setattr(ms, "SERIES", ctx[0]); monkeypatch.setattr(ms, "CATALOG", ctx[1])
    f = lambda t: ms._serie(t).get("metrica")
    assert f("quanto gas ha consumato la caldaia negli ultimi 7 giorni?") == "consumi"
    assert f("analizza temperature e riscaldamento degli ultimi 7 giorni per ridurre i consumi") != "consumi"
    assert f("com'è andato il riscaldamento negli ultimi 7 giorni?") == "riscaldamento"
    assert ms._serie("ciao")["capacita"]["consumi"]


def test_verifica(ctx):
    d, *_ = chiedi(ctx, "Quanto abbiamo consumato di corrente e gas negli ultimi 7 giorni?")
    e = lambda t: [x[3] for x in cs.verifica(t, d)]
    assert e("Il gas è circa 38,4 m³, con 9,6 m³ il 24 dicembre. Dalla rete 168 kWh.") == ["corretto"] * 3
    assert e("Dalla rete abbiamo prelevato 33,6 kWh") == ["voce_errata"]
    assert e("Di gas 9,6 m³ il 23 dicembre") == ["giorno_errato"]
    assert e("Di gas 77 m³") == ["sconosciuto"]
    assert e("Il gas è una stima; in casa abbiamo consumato 168 kWh") == ["corretto"]


def test_apparecchio_in_funzione_non_e_un_andamento():
    import time
    from euri_home.analyses.consumi import riconosci
    adesso = time.time()
    assert riconosci("il climatizzatore sta andando?", adesso) is None
    assert riconosci("come sta andando il climatizzatore?", adesso).voci == ("clima",)
    assert riconosci("come sta andando il gas?", adesso).voci == ("gas",)
    assert riconosci("quanto sta andando il climatizzatore questa settimana?", adesso) is not None
