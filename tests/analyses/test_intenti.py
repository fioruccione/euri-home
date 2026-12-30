"""Frasi come si dicono davvero: quali chiedono i fatti di casa e quali no."""
import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from euri_home.analyses import diario as di

D = dt.date
ORA = dt.datetime(2026, 12, 27, 18, 0, tzinfo=ZoneInfo("Europe/Rome")).timestamp()
DIC, NOV, SETT, LUN = D(2026, 12, 1), D(2026, 11, 1), D(2026, 12, 20), D(2026, 12, 21)
IERI = D(2026, 12, 26)

SI = [
    ("Euri, raccontami cosa è successo di particolare in casa questo dicembre. C'è qualcosa che secondo te merita la mia attenzione?", DIC),
    ("Cosa è successo di particolare in casa questo dicembre?", DIC),
    ("raccontami dicembre", DIC),
    ("com'è andato dicembre in casa?", DIC),
    ("fammi un riassunto di dicembre", DIC),
    ("ciao Euri, mi fai un riepilogo di novembre?", NOV),
    ("c'è qualcosa in casa che merita la mia attenzione?", SETT),
    ("cosa è successo in casa? C'è qualcosa che merita attenzione?", SETT),
    ("devo preoccuparmi di qualcosa in casa?", SETT),
    ("ci sono stati problemi in casa questa settimana?", LUN),
    ("hai notato qualcosa di strano in casa ultimamente?", SETT),
    ("mi sono perso qualcosa in casa questa settimana?", LUN),
    ("sono stato via, cosa è successo in casa negli ultimi 5 giorni?", D(2026, 12, 22)),
    ("cosa è successo in casa mentre ero a Rimini questa settimana?", LUN),
    ("ieri è successo qualcosa di particolare?", IERI),
    ("cos'e' successo a casa ieri", IERI),
    ("novità in casa?", SETT),
    ("adesso dimmi cosa è successo a dicembre", DIC),
    ("com'è andata la settimana scorsa in casa?", D(2026, 12, 14)),
    ("dammi una panoramica dei fatti di casa di novembre", NOV),
    ("quali sono stati i fatti più importanti di dicembre?", DIC),
    ("c'è stato qualcosa di insolito a dicembre?", DIC),
    ("leggimi il diario di casa", SETT),
]
NO = [
    "ieri in casa è successo un disastro, mi si è rotto il bicchiere preferito", "ti racconto cosa è successo ieri in casa", "indovina cosa è successo in casa ieri",
    "cosa è successo nel film ieri?", "cosa è successo nel mondo a dicembre?", "cosa è successo a scuola ieri?", "cosa è successo a casa di mia sorella ieri?",
    "cosa succede se spengo la caldaia?", "cos'è successo a tuo fratello?", "ho la febbre, devo preoccuparmi?", "attenzione, il cane è scappato", "questo libro merita attenzione?",
    "raccontami una barzelletta", "raccontami una storia di Natale", "raccontami qualcosa di te", "raccontami di quando è nato Picasso a ottobre",
    "com'è andata la partita ieri?", "com'è andata ieri?", "ci sono problemi con la PS4?", "che problema c'è?", "sono a casa", "a dicembre andiamo in montagna",
    "che bello dicembre", "il compleanno di Anna è a dicembre", "come va la casa?", "tutto a posto in casa?", "chi c'è in casa?", "cosa posso cucinare a casa stasera?",
    "quanto gas abbiamo consumato a dicembre?", "com'è andato il riscaldamento in soggiorno questa settimana?", "la valvola di Marco è strana", "cosa è successo stanotte?",
    "sai fare il risotto?", "ricordi cosa ti ho detto ieri?", "c'è qualcosa di interessante da vedere in tv?", "spiegami la rivoluzione francese", "grazie, sei speciale", "buongiorno",
]


@pytest.mark.parametrize("testo,da", SI)
def test_chiede_i_fatti_di_casa(testo, da):
    r = di.riconosci(testo, ORA)
    assert r is not None and (r.tema, r.da) == ("tutto", da) and r.regola


@pytest.mark.parametrize("testo", NO)
def test_parla_d_altro(testo):
    assert di.riconosci(testo, ORA) is None


def test_seguito_dopo_una_frase_lunga():
    r = di.riconosci("E a novembre?", ORA, prima=(SI[0][0],))
    assert (r.tema, r.da, r.regola) == ("tutto", NOV, "seguito: accaduto")


def test_il_tema_tecnico_passa_prima_dalle_sue_analisi():
    t = "ci sono stati problemi col riscaldamento in casa a dicembre?"
    assert di.riconosci(t, ORA) is None and di.riconosci(t, ORA, anche_tecnico=True).regola == "problemi"


def test_senza_periodo_vale_anche_lo_stato_di_adesso():
    assert di.riconosci("c'è qualcosa in casa che merita la mia attenzione?", ORA).generica
    assert not di.riconosci("c'è qualcosa in casa che merita la mia attenzione questa settimana?", ORA).generica


# ---- seconda opinione sul significato: si chiede solo nei casi dubbi, e il periodo resta del codice
@pytest.mark.parametrize("testo,da,generica", [
    ("com'è filata in casa la settimana scorsa?", D(2026, 12, 14), False),
    ("fammi il punto su dicembre", DIC, False),
    ("qualcosa di cui dovrei occuparmi in casa?", SETT, True),
    ("mi aggiorni su quello che è capitato mentre ero in vacanza?", SETT, True),
])
def test_dubbio(testo, da, generica):
    assert di.riconosci(testo, ORA) is None
    r = di.dubbio(testo, ORA)
    assert (r.tema, r.da, r.generica, r.regola) == ("tutto", da, generica, "semantica")


@pytest.mark.parametrize("testo", ["buongiorno", "raccontami una barzelletta", "ti racconto cosa è successo ieri in casa", "cosa è successo nel film ieri?",
                                   "ieri è venuta mia sorella", "che cosa è successo il 14 luglio 1789?", "cosa è successo stanotte?", ""])
def test_senza_dubbio_non_si_disturba_il_modello(testo):
    assert di.dubbio(testo, ORA) is None
