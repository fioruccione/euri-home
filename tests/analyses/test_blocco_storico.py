"""Il blocco per il prompt tiene ogni valore legato al suo ambiente."""
from euri_home import mem_service as ms
from tests.analyses.test_verifica_narrazione import RISC, TEMP

IV = {"intervallo": {"da": "2026-12-18T18:05:00+01:00", "a": "2026-12-25T18:05:00+01:00", "giorni": 7.0}}


def test_ogni_riga_nomina_il_suo_ambiente():
    b = ms._rendi_blocco({**TEMP, **IV})
    for sez, nome in (("[CAMERA MATRIMONIALE]", "camera matrimoniale"), ("[CAMERA DI SAVERIO]", "camera di Saverio")):
        righe = b.split(sez)[1].split("\n[")[0].split("\n\n")[0].strip().splitlines()
        assert righe and all(r.startswith("- " + nome + ",") for r in righe)
    assert "18/12/2026 18:05" in b


def test_riscaldamento_distingue_le_grandezze():
    b = ms._rendi_blocco({**RISC, **IV})
    for atteso in ("temperatura rilevata da", "setpoint (temperatura impostata): medio 18,9°C [misura]",
                   "sopra il setpoint per 55 ore, sotto il setpoint per 64 ore", "fascia mattina (6-12): temperatura rilevata media 18,6°C [misura], setpoint medio 18,7°C [misura]",
                   "12 ore sopra e 9 ore sotto", "stimata 64 ore [deduzione", "non misura la temperatura ambiente"):
        assert atteso in b


def test_senza_risultati_nessun_blocco():
    assert ms._rendi_blocco({"metrica": "temperatura", "risultati": []}) is None


def test_domanda_di_capacita_non_e_un_analisi():
    r = ms.sq.riconosci
    assert r("Ma adesso hai accesso allo storico delle temperature di casa?", 1e9) is None
    assert r("hai lo storico delle temperature degli ultimi 7 giorni in camera?", 1e9) is not None
    assert r("Analizza lo storico delle temperature delle camere", 1e9) is not None


def test_riconosce_la_domanda_di_capacita():
    f = ms.sq.e_domanda_di_capacita
    assert f("Ma adesso hai accesso allo storico delle temperature di casa?")
    assert f("puoi consultare lo storico del riscaldamento?")
    for no in ("hai lo storico delle temperature degli ultimi 7 giorni?", "hai accesso allo storico dei consumi?",
               "che temperatura c'è adesso?", "Analizza lo storico delle temperature delle camere"):
        assert not f(no)
