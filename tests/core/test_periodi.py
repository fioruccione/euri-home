"""La tabella comune dei periodi e il fatto che tutti i componenti la usino davvero."""
import datetime as dt
import json
import pathlib

import pytest

from euri_core import periodi, temporale as t
from euri_core.fusi import iana
from euri_core.lang_it.periodi import leggi
from euri_home.analyses import consumi as cs, diario as di, series_query as sq

from . import prova_casi as p

P = json.loads((pathlib.Path(__file__).parent / "casi" / "casi_periodi.json").read_text(encoding="utf-8"))
ADESSO = p.us(P["adesso"])


@pytest.mark.parametrize("caso", P["chiavi"], ids=lambda c: "-".join(map(str, c["p"])))
def test_significato(caso):
    assert not p.controlla_periodo(t, periodi, iana, P, caso)


@pytest.mark.parametrize("caso", P["frasi"], ids=lambda c: c["t"])
def test_frase(caso):
    assert not p.controlla_frase(t, leggi, iana, P, caso)


@pytest.mark.parametrize("caso", P["frasi"], ids=lambda c: c["t"])
def test_tutti_i_componenti_usano_lo_stesso_intervallo(caso):
    c = t.contesto(ADESSO, iana(P["zona"])); r = periodi.risolvi(c, periodi.Periodo(*caso["p"])); ts = ADESSO / 1e6
    da, a, oggi = periodi.giorni(c, r); ieri = t.data_locale(ADESSO, c.zona) - dt.timedelta(1)
    x = cs.riconosci("quanto gas abbiamo consumato %s?" % caso["t"], ts)
    y = di.riconosci("cosa è successo in casa %s?" % caso["t"], ts)
    z = sq.riconosci("com'è andato il riscaldamento in cucina %s?" % caso["t"], ts)
    assert (x.da, x.a, x.oggi) == (y.da, y.a, y.oggi) == (da, min(a, ieri), oggi)
    assert (round(z.da * 1e6), round(z.a * 1e6)) == (r["inizio"], r["fine"])
    assert (z.corrente_da is not None) == oggi


def test_la_tabella_non_usa_il_modo_predefinito_della_libreria():
    assert all(modo in ("COMPLETI", "CORRENTE", "COMPLETI_E_CORRENTE", "MOBILE") for _, _, modo, _ in periodi.TABELLA.values())


def test_intervallo_che_finisce_piu_avanti_resta_nel_suo_anno():
    c = t.contesto(ADESSO, iana(P["zona"])); oggi = t.data_locale(ADESSO, c.zona)
    x = leggi("dal 20 al 30 dicembre", oggi)
    assert x == periodi.Periodo("DATE", 1, "2026-12-20", "2026-12-30")
    r = periodi.risolvi(c, x)                      # quello che deve ancora venire non c'e'
    assert r["fine"] == ADESSO and periodi.giorni(c, r) == (dt.date(2026, 12, 20), dt.date(2026, 12, 27), True)
    assert leggi("dal 28 dicembre al 3 gennaio", oggi) == periodi.Periodo("DATE", 1, "2026-12-28", "2027-01-03")


def test_fascia_nell_ora_doppia_vale_la_prima_volta():
    c = t.contesto(ADESSO, iana(P["zona"]))
    assert periodi.fascia(c, dt.date(2026, 10, 24), "22:30", dt.date(2026, 10, 25), "02:30") == (p.us("2026-10-24T22:30:00+02:00"), p.us("2026-10-25T02:30:00+02:00"))


def test_periodo_che_deve_ancora_venire_non_diventa_un_altro():
    assert sq.riconosci("com'è andato il riscaldamento a gennaio 2030?", ADESSO / 1e6) is None


@pytest.mark.parametrize("testo,motivo", [
    ("il 31 novembre", "INESISTENTE"), ("a marzo 0000", "INESISTENTE"), ("negli ultimi 500 giorni", "OLTRE_LIMITE"), ("negli ultimi quaranta giorni", "NON_CAPITO"),
    ("a novembre o a dicembre", "PIU_PERIODI"), ("dal 30 dicembre 2025 al 20 dicembre 2025", "ROVESCIATO")])
def test_un_periodo_inutilizzabile_non_diventa_un_altro(testo, motivo):
    ts = ADESSO / 1e6
    for r in (cs.riconosci("quanto gas abbiamo consumato %s?" % testo, ts), di.riconosci("cosa è successo in casa %s?" % testo, ts),
              sq.riconosci("com'è andato il riscaldamento in cucina %s?" % testo, ts)):
        assert r.irrisolto.motivo == motivo and r.da is None and r.a is None
    assert di.ha_periodo("e %s?" % testo, ts)


def test_ore_dove_sono_supportate_e_dove_no():
    ts = ADESSO / 1e6
    r = sq.riconosci("com'è andato il riscaldamento in cucina nelle ultime 168 ore?", ts)
    assert (r.a - r.da, r.irrisolto) == (168 * 3600, None)
    assert di.riconosci("cosa è successo in casa nelle ultime tre ore?", ts).irrisolto.motivo == "NON_SUPPORTATO"


def test_il_seguito_non_inventa_il_periodo():
    ts = ADESSO / 1e6; prima = ("quanto gas abbiamo consumato il 31 novembre?",)
    assert cs.riconosci("e la corrente?", ts, prima=prima).irrisolto.motivo == "INESISTENTE"
    r = cs.riconosci("e ieri?", ts, prima=prima)
    assert r.voci == ("gas",) and r.da == dt.date(2026, 12, 27) and r.irrisolto is None


def test_euri_riceve_il_motivo_e_nessun_dato(monkeypatch):
    from euri_home import mem_service as m
    monkeypatch.setattr(m, "CATALOG", type("C", (), {"by_role": lambda self, r: None})())
    monkeypatch.setattr(m.time, "time", lambda: ADESSO / 1e6)
    for q in ("quanto gas abbiamo consumato il 31 novembre?", "cosa è successo in casa il 31 novembre?", "com'è andato il riscaldamento il 31 novembre?"):
        r = m._serie(q)                            # SERIES non c'e': se cercasse qualcosa, qui si romperebbe
        assert r["metrica"] == "periodo" and "non esiste nel calendario" in r["blocco"] and r["dati"] == {"irrisolto": "INESISTENTE"}
    assert "400 giorni" in m._serie("com'è andato il riscaldamento negli ultimi 500 giorni?")["blocco"]
