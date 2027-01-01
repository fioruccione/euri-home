"""Impegni: proposta, conferma, correzione, scadenza, e la scelta per data invece che per parole."""
import datetime as dt
import time

import pytest

from euri_core.contracts import Turn
from euri_core.recall import recupera
from euri_core.scope import home_scope
from euri_home.ricordi import Ricordi
from euri_home.store_sqlite import SQLiteMemoryStore

H = home_scope(); OGGI = dt.date.today()


def g(k): return (OGGI + dt.timedelta(k)).isoformat()


class Banco:
    def __init__(self, d):
        self.s = SQLiteMemoryStore.open(d, H, create=True); self.ora = time.time(); self.prop = []; self.n = 0
        self.r = Ricordi(self.s, H, famiglia=("Ada", "Bruno"), chiedi=lambda m: self.prop, orologio=lambda: self.ora)

    def dice(self, chi, testo, fatto, giorno, ora=""):
        self.n += 1
        self.s.append_turn(Turn("t%d" % self.n, H, "user", chi, testo, self.ora - 60 + self.n, True, "s%d" % self.n), scope=H)
        self.prop = [dict(turno=0, citazione=testo, tipo="programma", soggetto="chi_scrive", fatto=fatto, giorno=giorno, ora=ora, durata="giorni", corregge="")]
        assert self.r.cerca(chi, chi.capitalize())
        for _ in range(300):
            e = self.r.elenco(chi)
            if not e["ricerca"]["in_corso"]: return e["da_confermare"]
            time.sleep(.01)
        raise AssertionError


@pytest.fixture
def b(tmp_path):
    x = Banco(tmp_path); yield x; x.s.close()


def test_vale_solo_se_confermato_e_solo_per_chi_lo_dice(b):
    v, = b.dice("ada", "domani cena da Marta alle otto", "Cena da Marta", g(1), "20:00")
    assert (v["fatto"], v["giorno"], v["ora"]) == ("Cena da Marta", g(1), "20:00") and b.r.impegni("ada") == []
    b.r.conferma("ada", v["id"])
    i, = b.r.impegni("ada"); assert (i["testo"], i["giorno"], i["ora"]) == ("Cena da Marta", g(1), "20:00") and b.r.impegni("bruno") == []


def test_finestra_e_scadenza(b):
    v, = b.dice("ada", "tra cinque giorni cena da Marta", "Cena da Marta", g(5)); b.r.conferma("ada", v["id"])
    assert b.r.impegni("ada") == []                                       # lontano: lo trova la ricerca, con il suo giorno scritto
    f, = recupera(b.s, scope=H, actor="ada", query="quando vado a cena da Marta?", now=b.ora).fatti; assert str((OGGI + dt.timedelta(5)).year) in f.testo
    for k, vede in ((4, 1), (5, 1), (6, 1), (7, 0)):
        b.ora = dt.datetime.combine(OGGI + dt.timedelta(k), dt.time(12)).timestamp(); assert len(b.r.impegni("ada")) == vede, k
    assert b.r.elenco("ada")["confermati"] == []
    with pytest.raises(LookupError): b.r.conferma("ada", v["id"])


def test_spostato_corretto_rifiutato(b):
    v, = b.dice("ada", "domani cena da Marta alle otto", "Cena da Marta", g(1), "20:00"); b.r.conferma("ada", v["id"])
    assert b.dice("ada", "domani cena da Marta", "Cena da Marta", g(1)) == []                       # gia' noto
    w, = b.dice("ada", "domani cena da Marta alle nove", "Cena da Marta", g(1), "21:00"); b.r.conferma("ada", w["id"])
    assert [i["ora"] for i in b.r.impegni("ada")] == ["21:00"]                                      # la nuova ora prende il posto della vecchia
    n = b.r.correggi("ada", w["id"], "Cena da Marta e Luisa", g(0), ""); i, = b.r.impegni("ada"); assert (i["testo"], i["giorno"], i["ora"]) == ("Cena da Marta e Luisa", g(0), "")
    for x in (g(-3), "31/12"):
        with pytest.raises(ValueError): b.r.correggi("ada", n, "Cena da Marta e Luisa", x)
    assert len(b.r.impegni("ada")) == 1; b.r.rifiuta("ada", n); assert b.r.impegni("ada") == []
