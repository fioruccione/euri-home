"""Intervalli di date detti a voce: valgono per i consumi e per il diario."""
import datetime as dt

import pytest

from euri_home.analyses.consumi import _periodo

D, ORA = dt.date, dt.datetime(2026, 12, 27, 11, tzinfo=dt.timezone.utc).timestamp()
IERI = D(2026, 12, 26)


@pytest.mark.parametrize("testo,da,a,oggi", [
    ("dal 1 al 26 dicembre", D(2026, 12, 1), IERI, False),
    ("dal primo al 10 dicembre", D(2026, 12, 1), D(2026, 12, 10), False),
    ("dall'8 all'11 dicembre", D(2026, 12, 8), D(2026, 12, 11), False),
    ("tra il 10 e il 20 dicembre", D(2026, 12, 10), D(2026, 12, 20), False),
    ("il 24 e il 25 dicembre", D(2026, 12, 24), D(2026, 12, 25), False),
    ("dal 28 al 3 dicembre", D(2026, 11, 28), D(2026, 12, 3), False),
    ("dal 28 novembre al 3 dicembre", D(2026, 11, 28), D(2026, 12, 3), False),
    ("dal 10 dicembre", D(2026, 12, 10), IERI, True),
    ("dall'8 dicembre", D(2026, 12, 8), IERI, True),
    ("fino al 20 dicembre", D(2026, 12, 1), D(2026, 12, 20), False),
    ("l'8 dicembre", D(2026, 12, 8), D(2026, 12, 8), False),
    ("il 24 dicembre", D(2026, 12, 24), D(2026, 12, 24), False),
])
def test_intervalli(testo, da, a, oggi):
    assert _periodo("quanto gas abbiamo consumato " + testo + "?", ORA, "Europe/Rome") == (da, a, oggi)
