"""Impegni con data: il modello propone il giorno, il codice lo accetta solo se torna con le parole della persona."""
import datetime as dt

import pytest

from euri_core.contracts import Turn
from euri_core.estrazione import controlla, giorno_impegno
from euri_core.recall import _cerca_turni
from euri_core.scope import home_scope
from euri_home.store_sqlite import SQLiteMemoryStore

H = home_scope(); T = dt.datetime(2026, 11, 18, 21, 0).timestamp()        # mercoledi'


def uno(testo, fatto, giorno, ora="", tipo="programma", cit=None, sogg="chi_scrive"):
    return controlla([dict(turno=0, citazione=cit or testo, tipo=tipo, soggetto=sogg, fatto=fatto, giorno=giorno, ora=ora, durata="giorni", corregge="")],
                     [Turn("u", H, "user", "ada", testo, T, True, "s")], attore="ada", nome="Ada", famiglia=("Bruno",))[0]


@pytest.mark.parametrize("testo,giorno,buono", [
    ("domani cena da Marta", "2026-11-19", True), ("domani cena da Marta", "2026-11-20", False), ("dopodomani cena da Marta", "2026-11-20", True),
    ("sabato cena da Marta", "2026-11-21", True), ("sabato cena da Marta", "2026-11-22", False), ("cena da Marta", "2026-11-17", False),
    ("cena da Marta", "2027-12-01", False), ("cena da Marta", "sabato", False), ("cena da Marta", "", False), ("il 31 dicembre cena da Marta", "2026-12-31", True)])
def test_il_giorno_deve_tornare(testo, giorno, buono):
    assert (giorno_impegno(giorno, testo, T) is not None) is buono
    assert uno(testo, "Cena da Marta", giorno).accettato is buono


def test_ora_soggetto_e_controlli_di_sempre():
    e = uno("sabato alle otto cena con Bruno da Marta", "Cena con Bruno da Marta", "2026-11-21", "20:00")
    assert (e.accettato, e.giorno, e.ora) == (True, "2026-11-21", "20:00")
    assert uno("sabato cena da Marta", "Cena da Marta", "2026-11-21", "tardi").ora == ""
    for x in (uno("sabato Bruno parte", "Bruno parte", "2026-11-21", sogg="altra_persona"), uno("sabato cena da Marta?", "Cena da Marta", "2026-11-21"),
              uno("forse sabato cena da Marta", "Cena da Marta", "2026-11-21"), uno("sabato cena da Marta", "Cena da Marta e Luisa", "2026-11-21"),
              uno("sabato ho la visita per l'allergia", "Visita per l'allergia", "2026-11-21")):
        assert not x.accettato, x
    assert uno("la caldaia sta in cantina", "La caldaia sta in cantina", "2026-11-21", tipo="impianto").giorno == ""     # il giorno conta solo per i programmi


def test_ora_solo_se_detta_e_feste_del_calendario():
    for testo, ora, vale in (("sabato cena da Marta", "21:00", ""), ("sabato cena da Marta alle nove", "21:00", "21:00"), ("sabato cena da Marta alle 9 e mezza", "09:30", "09:30"),
                             ("sabato cena da Marta all'una", "13:00", "13:00"), ("sabato cena da Marta con due amici", "14:00", ""), ("sabato a mezzogiorno pranzo da Marta", "12:00", "12:00")):
        e = uno(testo, "Pranzo o cena da Marta", "2026-11-21", ora); assert e.accettato and e.ora == vale, (testo, e)
    assert uno("questo anno lo passo da Marta", "Ada passa il Capodanno da Marta", "2026-12-31").accettato
    assert not uno("sabato lo passo da Marta", "Ada passa il Capodanno da Marta", "2026-11-21").accettato


def test_due_giorni_due_impegni():
    t = [Turn("u%d" % i, H, "user", "ada", x, T + i, True, "s") for i, x in enumerate(("domani ho la palestra", "sabato ho la palestra", "ricorda, domani palestra"))]
    p = [dict(turno=i, citazione=x.raw_text, tipo="programma", soggetto="chi_scrive", fatto="Ada ha la palestra", giorno=g, ora="", durata="giorni", corregge="")
         for i, (x, g) in enumerate(zip(t, ("2026-11-19", "2026-11-21", "2026-11-19")))]
    e = [x for x in controlla(p, t, attore="ada", nome="Ada") if x.accettato]
    assert [(x.giorno, len(x.altre_prove)) for x in e] == [("2026-11-19", 1), ("2026-11-21", 0)]


def test_chiedere_un_ricordo_non_toglie_i_racconti(tmp_path):
    """Con «ti ricordi» i messaggi vicini riempivano i posti, e il racconto giusto, ottavo su quindici, restava fuori."""
    s = SQLiteMemoryStore.open(tmp_path, H, create=True); n = 0
    for c in range(10):
        for k in range(6):
            x = ("la gita al lago numero %d" % c if c < 9 else "la gita al lago con Marta e tutta la compagnia del mare") if k == 2 else "chiacchiere %d %d" % (c, k)
            s.append_turn(Turn("t%d" % n, H, "user", "ada", x, T + c * 9000 + k, True, "s%d" % c), scope=H); n += 1
    q = "ti ricordi la gita al lago?"
    senza, con = ([t.raw_text for t in _cerca_turni(s, scope=H, actor="ada", query=x, now=T + 1e6, cap=14)] for x in ("la gita al lago?", q))
    s.close()
    assert len(con) == 14 and sum("gita" in x for x in con) >= 10 and any("chiacchiere" in x for x in con)
    assert {x for x in senza if "gita" in x} == {x for x in con if "gita" in x}
