"""Una casa diversa: senza fotovoltaico, senza gas, o con sensori che non hanno ancora mandato niente."""
import dataclasses

import pytest

from euri_home import casa
from euri_home import mem_service as ms
from euri_home.analyses import Window, Reader, bilancio as bl, consumi as cs, diario as dr, gas
from euri_home.catalog import load_catalog

from test_consumi import D, FV, GAS, HOME, IMM, ORA, ROME, chiedi, ctx, semina      # noqa: F401


@pytest.fixture
def senza_fv(monkeypatch):
    monkeypatch.setattr(cs, "ASSENTI", frozenset({"fotovoltaico"}))


def senza(ctx, *ids):
    s, c = ctx
    return s, dataclasses.replace(c, entities=tuple(e for e in c.entities if e.id not in ids))


def test_senza_pannelli_il_consumo_e_il_prelievo(ctx, senza_fv):
    c = senza(ctx, FV, IMM)
    _, v, b = chiedi(c, "Quanto abbiamo consumato di corrente negli ultimi 7 giorni?")
    assert set(v) == {"casa", "rete"} and v["casa"]["totale"] == v["rete"]["totale"] == pytest.approx(168.0)
    assert v["casa"]["oggi"]["valore"] == pytest.approx(9.0)
    assert "non ci sono pannelli" in b and "fotovoltaico -" not in b and "immess" not in b


def test_lo_stesso_numero_anche_nel_diario_e_nella_notte(ctx, senza_fv):
    s, c = senza(ctx, FV, IMM); rd = Reader(s, c, HOME); g = D(2026, 12, 22)
    assert dr._serie_giorni(rd, c, cs.CASA_TOT, g, g, "Europe/Rome")[0]["valore"] == pytest.approx(24.0)
    assert bl._voce(rd, c, cs.CASA_TOT, ORA - 5 * 3600 - 2400, ORA - 2 * 3600 - 2400, ROME) == pytest.approx([1.0] * 3)


def test_se_manca_ma_non_e_dichiarato_il_totale_non_si_inventa(ctx):
    _, v, _ = chiedi(senza(ctx, FV, IMM), "Quanto abbiamo consumato di corrente negli ultimi 7 giorni?")
    assert "casa" not in v and not v["fotovoltaico"]["disponibile"]


def test_chiedere_di_un_impianto_che_non_c_e(ctx, senza_fv):
    d, _, b = chiedi(senza(ctx, FV, IMM), "Quanto ha prodotto il fotovoltaico ieri?")
    assert d["risultati"] == [] and "l'impianto non c'è" in b and "fotovoltaico" in b


def test_senza_gas_nessuna_stima(ctx):
    s, c = senza(ctx, GAS); w = Window(D(2026, 12, 22), ORA - 86400, ORA, None)
    assert gas.analyse(Reader(s, c, HOME), w)["notes"] == []
    assert "resta una stima" in gas.analyse(Reader(*ctx, HOME), w)["notes"][0]


def test_capacita_solo_con_dati(ctx, monkeypatch):
    monkeypatch.setattr(ms, "SERIES", ctx[0]); monkeypatch.setattr(ms, "CATALOG", ctx[1])
    cap = ms._capacita()
    assert len(cap["consumi"]) == 4 and cap["temperatura"] == [] and cap["riscaldamento"] == [] and not cap["valvole"]
    monkeypatch.setattr(cs, "ASSENTI", frozenset({"gas"}))
    assert not any("gas" in x for x in ms._capacita()["consumi"])


def test_dichiarazioni_sbagliate_fermano_l_avvio():
    base = dict(casa.CASA)
    casa.valida(dict(base, impianti_assenti=["gas"]))
    with pytest.raises(ValueError, match="non riconosciuti"):
        casa.valida(dict(base, impianti_assenti=["solare"]))
    with pytest.raises(ValueError, match="ha un sensore"):
        casa.valida(dict(base, impianti_assenti=["fotovoltaico"]))
