"""Frasi brevi: l'argomento viene dai messaggi prima, e ciò che si esclude ("non del riscaldamento") non è una richiesta."""
import datetime as dt

import pytest

from euri_home import mem_service as ms
from euri_home.analyses import consumi as cs, seguito as sg
from tests.analyses.test_consumi import D, ORA, ctx  # noqa: F401

PANNELLI = "stavo pensando di aumentare i pannelli fotovoltaici, la casa permette di montare altri 3kw sul lato sud ovest, "\
           "cosi avrei corrente fino a tardo pomeriggio"
CORREGGE = "stavamo parlando di fotovoltaico no del riscaldamento"


@pytest.mark.parametrize("testo,atteso", [
    (CORREGGE, "stavamo parlando di fotovoltaico "),
    ("non il riscaldamento, il gas di ieri", ", il gas di ieri"),
    ("parlavo del gas, non dell'elettricità", "parlavo del gas, "),
    # qui il no non esclude un argomento
    ("no il riscaldamento di ieri", None), ("no, il riscaldamento di ieri", None), ("non consumiamo troppo gas?", None),
    ("il gas no, il riscaldamento sì", None), ("perché il riscaldamento non parte?", None), ("ti ho detto di no. Il gas?", None)])
def test_esclusi(testo, atteso):
    assert sg.senza_esclusi(testo) == (testo if atteso is None else atteso)


@pytest.fixture
def servizio(ctx, monkeypatch):  # noqa: F811
    monkeypatch.setattr(ms, "SERIES", ctx[0]); monkeypatch.setattr(ms, "CATALOG", ctx[1])
    monkeypatch.setattr(ms.time, "time", lambda: ORA); monkeypatch.setattr(ms, "INTENTO_URL", "http://finto")
    chieste = []
    def risponde(esito):
        monkeypatch.setattr(ms, "_significato", lambda t, a=None, p="", tema=None: chieste.append((t, a)) or (esito if a else "no"))
        return chieste
    return risponde


def test_la_conversazione_vera(servizio):
    chieste = servizio("si")
    r = ms._serie("tu li puoi vedere", [PANNELLI])
    assert (r["metrica"], r["seguito"], r["dati"]["voci"]) == ("consumi", True, ["fotovoltaico"]) and chieste[-1][1] == "produzione del fotovoltaico"
    r = ms._serie(CORREGGE, [PANNELLI, "tu li puoi vedere"])
    assert r["metrica"] == "consumi" and r["dati"]["voci"] == ["fotovoltaico"] and ms._argomento(CORREGGE, [])["nome"] == "produzione del fotovoltaico"
    r = ms._serie("trova i fati storici e fai una proizione", [PANNELLI, "tu li puoi vedere", CORREGGE])
    assert r["metrica"] == "consumi" and r["dati"]["voci"] == ["fotovoltaico"]


@pytest.mark.parametrize("esito", ["no", "non disponibile"])
def test_senza_un_si_nessun_dato(servizio, esito):
    servizio(esito)
    r = ms._serie("ci devo ragionare", [PANNELLI])
    assert not r["riconosciuto"] and r["significato"] == esito


def test_il_modello_non_si_interpella_senza_motivo(servizio):
    chieste = servizio("si")
    for t, prima in (("tu li puoi vedere", []), ("tu li puoi vedere", ["ieri ho visto un bel film"]),
                     ("quanto consuma la tv?", [PANNELLI]), ("ti racconto una cosa", [PANNELLI]), ("e adesso?", [PANNELLI]),
                     ("e in cucina?", [PANNELLI]), ("e stanotte?", [PANNELLI])):
        n = len(chieste); r = ms._serie(t, prima)
        assert not r.get("seguito") and not any(a for _, a in chieste[n:]), t


def test_luogo_o_periodo_bastano_al_codice(servizio):
    chieste = servizio("no")
    temp = "che temperatura c'era in cucina ieri?"
    r = ms._serie("e in garage?", [temp])
    prec = ms._serie(temp)
    assert r["metrica"] == "temperatura" and r["zone"] == ["garage"] and r["dati"]["periodo"] == prec["dati"]["periodo"]
    r = ms._serie("e il 24 dicembre?", [temp, "e in garage?"])
    assert "messaggio: giovedì 24 dicembre." in r["blocco"]
    assert r["zone"] == ["garage"] and "24/12/2026 00:00" in r["blocco"]
    r = ms._serie("e oggi?", ["quanto gas abbiamo consumato ieri?"])
    assert r["dati"]["voci"] == ["gas"] and " a sabato" not in r["blocco"].splitlines()[0]
    r = ms._serie("e a novembre 2025?", [temp])               # nessuna lettura: non si promette che i dati ci siano
    assert "i dati ci sono" not in r["blocco"].lower()
    assert not chieste


def test_un_periodo_impossibile_lo_dice(servizio):
    servizio("si")
    assert ms._serie("e il 31 novembre?", ["che temperatura c'era in cucina ieri?"])["metrica"] == "periodo"


def test_chi_ha_gia_avuto_i_numeri_li_vede_giorno_per_giorno():
    a = sg.in_corso(["quanto gas abbiamo consumato ieri?"], ORA)
    r = sg.richiesta("fammi vedere meglio", a, ORA, D(2026, 11, 11))
    assert (r.voci, r.a - r.da) == (("gas",), dt.timedelta(days=sg.GIORNI - 1))
    a = sg.in_corso([PANNELLI], ORA)
    assert sg.richiesta("tu li puoi vedere", a, ORA, D(2026, 11, 21)).da == D(2026, 11, 21)


def test_un_altro_argomento_chiude_quello_di_prima():
    assert sg.in_corso([PANNELLI, "quanto consuma la tv?"], ORA) is None
    assert sg.in_corso([PANNELLI, "che temperatura c'era ieri in cucina?"], ORA).tipo == "temperatura"


def test_chi_corregge_ripete_la_domanda_di_prima(servizio):
    chieste = servizio("no")
    prima = ["com'è andato il riscaldamento in soggiorno ieri?", "e il 24 dicembre?"]
    r = ms._serie("ma parlavo del gas, non del riscaldamento", prima)
    assert r["dati"]["voci"] == ["gas"] and (r["dati"]["da"], r["dati"]["a"]) == ("2026-12-24", "2026-12-24") and "9,6" in r["blocco"]
    r = ms._serie("no il riscaldamento, non il gas", ["quanto gas abbiamo consumato il 24 dicembre?"])
    assert r["metrica"] == "riscaldamento" and "24/12/2026 00:00 al 25/12/2026 00:00" in r["blocco"]
    # senza una conversazione prima, o se la frase dice gia' tutto, non c'e' niente da ripetere
    assert not ms._serie("ma parlavo del gas, non del riscaldamento", [])["riconosciuto"]
    r = ms._serie("ma parlavo del gas di ieri, non del riscaldamento", prima)
    assert r["dati"]["da"] == "2026-12-26"
    assert not chieste
