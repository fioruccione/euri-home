import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from guardia import Errore, GRUPPO, Guardia

Z = ZoneInfo("Europe/Rome"); T = lambda h, m=0, s=0, g=1: dt.datetime(2027, 1, g, h, m, s, tzinfo=Z).timestamp()
GIA, GAR, FIN, ANTI, BELL = "image.giardino", "image.garage", "binary_sensor.finestrone", "automation.anti", "event.campanello"
SENSORI = [dict(id=GIA, nome="giardino", frase="Movimento in giardino", come="orario", modo="raggruppa"), dict(id=GAR, nome="garage", frase="Movimento in garage", come="orario", modo="raggruppa"),
           dict(id=FIN, nome="finestrone", frase="Finestrone aperto", come="acceso", modo="subito"),
           dict(id=ANTI, nome="anti-distacco", frase="Anti-distacco intervenuto", come="attributo", attributo="last_triggered", modo="subito"),
           dict(id=BELL, nome="campanello", frase="Campanello", come="orario", modo="registro")]
img = lambda t: dt.datetime.fromtimestamp(t, Z).strftime("%Y-%m-%dT%H:%M:%S")


@pytest.fixture
def g():
    x = Guardia(SENSORI); x.pulse(GIA, img(T(15)), T(20)); x.pulse(GAR, img(T(14)), T(20)); x.pulse(FIN, "off", T(20)); x.pulse(BELL, "2027-01-01T10:00:00+00:00", T(20))
    x.pulse(ANTI, "on", T(20), {"last_triggered": "2026-12-30T20:00:00+00:00"})
    return x


def test_accende_e_finisce_da_sola(g):
    assert g.accendi("ada", T(2, g=2), T(21)) == ["Sentinella accesa fino alle 2:00."] and g.vista()["attiva"]
    assert g.tempo(T(23)) == [] and g.tempo(T(2, 0, 5, 2)) == ["Sentinella finita alle 2:00. Nessuno scatto dai sensori."] and not g.attiva and g.tempo(T(3, g=2)) == []


@pytest.mark.parametrize("fino", [T(20), T(21), T(10, g=2)])
def test_sempre_con_una_scadenza(g, fino):
    with pytest.raises(Errore): g.accendi("ada", fino, T(21))


def test_da_spenta_tace_e_il_vecchio_non_e_nuovo(g):
    assert g.pulse(GIA, img(T(20, 30)), T(20, 30, 20)) == []; g.accendi("ada", T(23), T(21))
    assert g.pulse(GIA, img(T(20, 30)), T(21, 1)) == [] and g.pulse(GAR, img(T(20, 59)), T(21, 1)) == []      # successo prima di accenderla
    assert g.pulse(GIA, "unavailable", T(21, 2)) == [] and g.pulse(GIA, img(T(20, 30)), T(21, 3)) == []       # torna con lo stesso orario
    assert g.pulse("sensor.altro", "1", T(21, 3)) == [] and g.pulse(GIA, "pippo", T(21, 4)) == []


def test_raggruppa(g):
    g.accendi("ada", T(23), T(21)); assert g.pulse(GIA, img(T(21, 5)), T(21, 5, 20)) == ["Movimento in giardino alle 21:05."]
    for m in (7, 9): assert g.pulse(GIA, img(T(21, m)), T(21, m, 20)) == []
    assert g.pulse(GAR, img(T(21, 9)), T(21, 9, 30)) == ["Movimento in garage alle 21:09."]
    assert g.tempo(T(21, 5, 20) + GRUPPO) == ["Movimento in giardino ancora 2 volte, l'ultima alle 21:09."] and g.pulse(GIA, img(T(21, 40)), T(21, 40, 9)) == ["Movimento in giardino alle 21:40."]
    assert g.spegni(T(22)) == ["Sentinella spenta alle 22:00. giardino: 4 volte (21:05, 21:07, 21:09, 21:40); garage: 1 volta (21:09)."]


def test_piu_di_rado_ma_mai_in_silenzio(g):
    g.accendi("ada", T(8, g=2), T(21)); n = [x for k in range(0, 18000, 300) for x in g.pulse(GIA, img(T(21, 1) + k), T(21, 1) + k + 20) + g.tempo(T(21, 1) + k + 290)]
    assert 8 <= len(n) <= 14 and [i for i, x in enumerate(n) if "più di rado" in x] == [3]
    assert g.pulse(GAR, img(T(2, 30, g=2)), T(2, 30, 20, 2)) == ["Movimento in garage alle 2:30."]         # il giardino non consuma gli avvisi del garage
    assert g.pulse(FIN, "on", T(3, g=2)) == ["Finestrone aperto alle 3:00."] and g.pulse(FIN, "on", T(3, 1, g=2)) == [] and g.pulse(FIN, "off", T(3, 2, g=2)) == []
    assert g.pulse(ANTI, "on", T(3, 5, 2, 2), {"last_triggered": "2027-01-02T02:05:00+00:00"}) == ["Anti-distacco intervenuto alle 3:05."] and g.pulse(ANTI, "off", T(3, 6, g=2), {}) == []


def test_campanello_solo_nel_riepilogo(g):
    g.accendi("ada", T(23), T(21)); assert g.pulse(BELL, "2027-01-01T20:10:00.123+00:00", T(21, 10, 1)) == [] and "campanello: 1 volta (21:10)" in g.spegni(T(22))[0]


def test_collegamento_perso(g):
    g.accendi("ada", T(23), T(21)); assert g.collegamento(False, T(21, 10)) == [] and g.collegamento(False, T(21, 11)) == []
    assert g.collegamento(True, T(21, 30)) == ["Sono tornata: dalle 21:10 alle 21:30 non ricevevo i sensori."]
    assert g.pulse(GIA, img(T(21, 20)), T(21, 30)) == ["Movimento in giardino alle 21:20."]                  # successo mentre era cieca: lo recupera
    assert g.collegamento(False, T(21, 40)) == [] and g.collegamento(True, T(21, 41)) == [] and "per 20 minuti non ho ricevuto nessun sensore" in g.spegni(T(22))[0]
    g.collegamento(False, T(22, 1))
    with pytest.raises(Errore): g.accendi("ada", T(23), T(22, 2))


def test_sensore_muto_e_situazione_di_partenza(g):
    g.pulse(GAR, "unavailable", T(20, 50)); g.pulse(FIN, "on", T(20, 55)); a, = g.accendi("ada", T(23), T(21)); assert "garage non risponde; finestrone risulta già aperto" in a
    f, = g.spegni(T(22)); assert "Nessuno scatto dai sensori che rispondevano" in f and "garage muto per 60 minuti" in f


@pytest.mark.parametrize("riparte,attesa", [(T(22), True), (T(23, 30), False)])
def test_riavvio(g, riparte, attesa):
    import json
    g.accendi("ada", T(23), T(21)); g.pulse(GIA, img(T(21, 5)), T(21, 5, 9)); g.tempo(T(21, 30)); h = Guardia(SENSORI, stato=json.loads(json.dumps(g.turno))); h.riprendi(riparte)
    for i, v in g.visti.items(): h.pulse(i, v, riparte, {"last_triggered": v})
    if attesa:
        assert h.collegamento(True, riparte) == ["Sono tornata: dalle 21:30 alle 22:00 non ricevevo i sensori."] and h.tempo(riparte) == [] and h.attiva
    else:
        f = h.collegamento(True, riparte) + h.tempo(riparte); assert "finita alle 23:00. giardino: 1 volta" in f[-1] and "non ho ricevuto" in f[-1] and not h.attiva


def test_prima_immagine_di_una_telecamera_e_riavvio_senza_doppioni(g):
    """Caso vero: la telecamera non aveva mai dato un'immagine e il suo primo movimento sarebbe stato ignorato."""
    import json
    h = Guardia(SENSORI); h.pulse(GAR, "unknown", T(20)); h.accendi("ada", T(23), T(21)); assert h.pulse(GAR, img(T(21, 49, 16)), T(21, 49, 34)) == ["Movimento in garage alle 21:49."]
    k = Guardia(SENSORI, stato=json.loads(json.dumps(h.turno))); k.riprendi(T(21, 55)); assert k.pulse(GAR, img(T(21, 49, 16)), T(21, 55)) == [] and k.pulse(GIA, img(T(21, 52)), T(21, 55)) == ["Movimento in giardino alle 21:52."]
    v = Guardia(SENSORI); v.accendi("ada", T(23), T(21)); assert v.pulse(GAR, img(T(20, 30)), T(21, 1)) == []           # vecchia, vista per la prima volta
