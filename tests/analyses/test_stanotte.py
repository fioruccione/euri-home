"""«Stanotte» è la notte 22:30-6:30, un commento non è una richiesta di rapporto, e i dati si
fermano dove si ferma l'archivio (26 dicembre 2026: conversazione reale con Euri)."""
import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from euri_home import mem_service as ms
from euri_home.analyses import series_query as sq
from tests.analyses.test_series_query import H, HOME, MATRI, SOGG, ctx  # noqa: F401

T = lambda *a: dt.datetime(*a, tzinfo=ZoneInfo("Europe/Rome")).timestamp()
ORA = T(2026, 12, 26, 7, 30)
NOTTE = (T(2026, 12, 25, 22, 30), T(2026, 12, 26, 6, 30))


@pytest.mark.parametrize("testo", [
    "le valvole sono poco affidabili  alla fine il piano e' rimsato tra i 16 e i 19 gradi",
    "il termostato è vecchio", "secondo me le valvole non funzionano bene", "la caldaia ha dieci anni"])
def test_un_opinione_non_e_una_richiesta(testo):
    assert sq.riconosci(testo, ORA) is None


@pytest.mark.parametrize("testo", [
    "ho dormito molto meglio con la temperatura impostata come questa notte",
    "stanotte faceva caldo in camera", "ieri il riscaldamento era troppo alto"])
def test_un_racconto_porta_dati_ma_non_un_rapporto(testo):
    r = sq.riconosci(testo, ORA)
    assert r and r.commento and r.metrica == "temperatura" and not r.fasce


@pytest.mark.parametrize("testo", [
    "che temperatura c'è stata stanotte?", "com'è andato il riscaldamento questa notte in camera",
    "ciao Euri, come è andata la temperatura la scorsa notte", "quanti gradi c'erano ieri notte",
    "dimmi se il riscaldamento stanotte era acceso"])
def test_stanotte_e_la_notte_giusta(testo):
    r = sq.riconosci(testo, ORA)
    assert r and not r.commento and (r.da, r.a) == NOTTE and r.periodo == "notte" and not r.fasce


@pytest.mark.parametrize("testo", [
    "com'è andato il riscaldamento?", "Analizza lo storico delle temperature delle camere",
    "temperature camere ultimi 7 giorni", "com'è andato il riscaldamento nelle camere negli ultimi 7 giorni, per fasce orarie?",
    "le valvole sono affidabili?", "ho freddo, com'è andato il riscaldamento ieri?"])
def test_le_richieste_restano_richieste(testo):
    r = sq.riconosci(testo, ORA)
    assert r and not r.commento and r.periodo == ""


def test_zone_della_notte():
    z = lambda t: set(sq.riconosci(t, ORA).zone)
    assert z("ho dormito meglio con la temperatura di questa notte") == {"corridoio"}
    assert z("che temperatura c'è stata stanotte al piano di sopra?") == {"camera_matrimoniale", "camera_saverio", "corridoio"}
    assert z("stanotte faceva caldo in camera di saverio") == {"camera_saverio"}
    assert sq.e_un_commento("le valvole sono poco affidabili")
    assert not sq.e_un_commento("dimmi la temperatura in cucina") and not sq.e_un_commento("temperatura cucina")


def test_notte_in_corso_futura_e_passata():
    f = sq.finestra_notte
    assert f("che temperatura c'è stata stanotte", T(2026, 12, 26, 2, 0)) == (NOTTE[0], T(2026, 12, 26, 2, 0))
    assert f("la scorsa notte", T(2026, 12, 26, 2, 0)) == (T(2026, 12, 24, 22, 30), T(2026, 12, 25, 6, 30))
    assert f("stanotte a quanto scende il termostato", T(2026, 12, 26, 21, 0)) is None
    assert f("stanotte ho dormito male", T(2026, 12, 26, 21, 0)) == NOTTE
    assert sq.riconosci("stanotte a quanto scende il termostato?", T(2026, 12, 26, 21, 0)) is None
    assert f("stanotte", T(2026, 3, 29, 9, 0)) == (T(2026, 3, 28, 22, 30), T(2026, 3, 29, 6, 30))   # ora legale


def test_sette_giorni_con_notte_resta_sette_giorni():
    r = sq.riconosci("temperatura di notte negli ultimi 7 giorni?", ORA)
    assert r.fasce and r.periodo == "" and r.a == ORA and r.corrente_da - r.da == 7 * 86400      # sette giorni interi, più oggi


def test_i_dati_si_fermano_dove_si_ferma_l_archivio(ctx):  # noqa: F811
    series, cat = ctx
    for e in (MATRI, SOGG):
        series.ingest_batch(stream="raw", entity_id=e, until_ts=H(20), scope=HOME)
    d = sq.esegui(series, cat, HOME, sq.RichiestaSerie("temperatura", ("camera_matrimoniale",), H(16), H(24)))
    assert d["intervallo"]["dati_incompleti"] and d["risultati"][0]["copertura_ore"] == 4
    b = ms._rendi_blocco(d)
    assert "DATI INCOMPLETI" in b and "arriva solo alle 20:00 del 05/01/2026" in b and "(4 ore)" in b
    d = sq.esegui(series, cat, HOME, sq.RichiestaSerie("temperatura", ("camera_matrimoniale",), H(21), H(24)))
    assert d["risultati"][0]["disponibile"] is False and "non disponibili" in ms._rendi_blocco(d)
    d = sq.esegui(series, cat, HOME, sq.RichiestaSerie("temperatura", ("camera_matrimoniale",), H(0), H(12)))
    assert not d["intervallo"]["dati_incompleti"] and "INCOMPLETI" not in ms._rendi_blocco(d)


def test_domande_su_una_cosa_non_sono_analisi():
    import time
    from euri_home.analyses.series_query import riconosci
    for q in ("dove sta la caldaia?", "dov'è la caldaia?", "di che marca sono le valvole?", "chi ha cambiato il termostato?"):
        assert riconosci(q, time.time()) is None, q
    assert riconosci("com'è andato il riscaldamento negli ultimi 7 giorni?", time.time()) is not None
