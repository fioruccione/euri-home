"""Bilancio della notte: la finestra giusta a cavallo di due giorni, il confronto con le altre notti, e niente di inventato se i dati mancano."""
import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from euri_core.ports import FrozenClock
from euri_core.precedence import Change
from euri_core.scope import Scope
from euri_home import mem_service as ms
from euri_home.analyses import bilancio as bl
from euri_home.catalog import load_catalog
from euri_home.store_series import HourlyRow, SeriesStore
from euri_home.store_sqlite import SQLiteMemoryStore

HOME, ROME, D = Scope("home"), ZoneInfo("Europe/Rome"), dt.date
T = lambda *a: dt.datetime(*a, tzinfo=ROME).timestamp()
ORA, FESTA = T(2027, 1, 1, 10, 37), D(2026, 12, 31)
CAT = load_catalog("config/sensors.esempio.yaml")
RETE, FV, IMM, GAS = (CAT.by_role(r).id for r in ("rete_energia", "fv_energia", "rete_immessa", "gas_stimato"))
ANTI = "automation.anti_distacco_contatore"


def riempi(s, fino, da=D(2026, 12, 10), buco=None):
    t = T(da.year, da.month, da.day)
    ore = []
    while t < fino:
        q = dt.datetime.fromtimestamp(t, ROME); festa = T(2026, 12, 31, 20) <= t < T(2027, 1, 1, 2)
        ore.append((t, 1.5 if festa else 0.5, 0.05 if T(2026, 12, 31, 19) <= t else 0.2 + 0.01 * (q.day % 3))); t += 3600
    for e, k, u in ((RETE, 1, "kWh"), (GAS, 2, "m³")):
        s.ingest_batch(stream="hourly", entity_id=e, until_ts=fino, scope=HOME, unit=u, hourly=[HourlyRow(start_ts=o[0], change=o[k]) for o in ore if o[0] != buco])
    for e in (FV, IMM):
        s.ingest_batch(stream="hourly", entity_id=e, until_ts=fino, scope=HOME, unit="kWh", hourly=[HourlyRow(start_ts=o[0], change=0.0) for o in ore])
    s.ingest_batch(stream="logbook", entity_id="*", until_ts=fino, scope=HOME, changes=[
        ("e%d" % i, Change(ANTI, x, "automazione", "avviata: x"), None) for i, x in enumerate((T(2026, 12, 20, 13), T(2026, 12, 31, 21, 15))) if x < fino])


@pytest.fixture
def apri(tmp_path):
    st = SQLiteMemoryStore.open(tmp_path, HOME, create=True, clock=FrozenClock(ORA, step=1.0)); s = SeriesStore(st)
    yield lambda *a, **k: (riempi(s, *a, **k), s)[1]
    st.close()


def fai(s, testo="cosa è successo stanotte?", ora=ORA):
    d = bl.esegui(s, CAT, HOME, bl.riconosci(testo, ora), ora); return d, bl.rendi(d)


@pytest.mark.parametrize("testo,tipo,giorno,sicura", [
    ("Ok euri   , cosa hai notato e capito dopo la nottata ?", "notte", 31, False), ("cosa è successo stanotte?", "notte", 31, True),
    ("come è andata la nottata a casa?", "notte", 31, True), ("com'è andata la nottata?", "notte", 31, False),
    ("è successo qualcosa di strano ieri sera?", "sera", 31, True), ("quanta corrente abbiamo consumato stanotte?", "notte", 31, True),
    ("cosa è successo la notte di capodanno?", "notte", 31, True), ("cosa è successo la notte del 24 dicembre?", "notte", 24, True)])
def test_riconosce(testo, tipo, giorno, sicura):
    r = bl.riconosci(testo, ORA); assert r and (r.tipo, r.giorno, r.sicura) == (tipo, D(2026, 12, giorno), sicura)


@pytest.mark.parametrize("testo", ["buonanotte Euri", "buona notte, che dici?", "stanotte ho dormito male", "ti racconto cosa è successo stanotte", "che film fanno stasera?",
                                   "cosa succede di solito di notte?", "quanto ha consumato il frigo stanotte?", "cosa è successo ieri?", "cosa è successo stasera?",
                                   "com'è andata ogni notte?", "cosa è successo di notte negli ultimi 7 giorni?"])
def test_non_e_un_bilancio(testo): assert bl.riconosci(testo, ORA) is None


def test_la_notte_giusta_a_ogni_ora():
    g = lambda t, *o: getattr(bl.riconosci(t, T(*o)), "giorno", None); q = "cosa è successo stanotte?"
    assert g(q, 2027, 1, 1, 1, 30) == FESTA and g(q, 2027, 1, 1, 21) is None
    assert g("cosa è successo la scorsa notte?", 2027, 1, 1, 1, 30) == D(2026, 12, 30) and g("cosa è successo la scorsa notte?", 2027, 1, 1, 21) == FESTA
    assert g("cosa è successo stasera?", 2027, 1, 1, 21) == D(2027, 1, 1)
    da, a = bl._finestra("notte", D(2026, 10, 24), "Europe/Rome"); assert (a - da) / 3600 == 13        # torna l'ora solare


def test_capodanno(apri):
    d, t = fai(apri(T(2027, 1, 1, 9)))
    casa = d["voci"][0]; assert casa["esito"] == "massimo" and casa["valore"] == pytest.approx(12.0) and casa["tipico"] == pytest.approx(6.0) and casa["attive"] == [("20:00", "02:00")]
    for x in ("notte tra giovedì 31 dicembre e venerdì 1 gennaio, dalle 19:00 alle 07:00", "12,0 kWh: il più alto rispetto a tutte le 14 notti prima", "dalle 20:00 alle 02:00; dopo, come le altre notti",
              "gas (stima): 0,6 m³: il più basso", "troppo carico: 1 volta alle 21:15", "non chi c'era"): assert x in t, (x, t)
    assert "ATTENZIONE" not in t


def test_notte_normale(apri):
    d, t = fai(apri(T(2027, 1, 1, 9)), "cosa è successo la notte del 28 dicembre?")
    assert d["fatti"] == [] and "come al solito" in t and "ben più del solito" not in t and "nessuna volta" in t


def test_archivio_fermo_a_meta(apri):
    s = apri(T(2026, 12, 31, 22)); d, t = fai(s, ora=T(2027, 1, 1, 1, 1))
    assert not d["completo"] and "solo fino alle 22:00" in t and d["voci"][0]["esito"] == "massimo" and "dopo, come le altre" not in t     # confronto a parita' di ore
    d, t = fai(s, "cosa è successo la notte del 31 dicembre?", T(2027, 1, 2, 9)); assert "solo fino alle 22:00" in t


def test_senza_dati_lo_dice(apri):
    d, t = fai(apri(T(2026, 12, 31, 18))); assert d["voci"] == [] and "non c'è ancora nulla" in t and "non vuol dire" in t


def test_buco_e_poche_notti(apri):
    d, t = fai(apri(T(2027, 1, 1, 9), da=D(2026, 12, 28), buco=T(2027, 1, 1, 3))); assert "solo fino alle 03:00" in t and "non ci sono abbastanza notti" in t


def test_nel_servizio(apri, monkeypatch):
    s = apri(T(2027, 1, 1, 9)); import contextlib
    monkeypatch.setattr(ms, "SERIES", s, raising=False); monkeypatch.setattr(ms, "CATALOG", CAT, raising=False); monkeypatch.setattr(ms, "SCOPE", HOME)
    monkeypatch.setattr(ms, "_STORE_LOCK", contextlib.nullcontext()); monkeypatch.setattr(ms, "_capacita", dict); monkeypatch.setattr(ms.time, "time", lambda: ORA)
    monkeypatch.setattr(ms, "INTENTO_URL", "x"); q = "Ok euri, cosa hai notato e capito dopo la nottata?"
    for detto, vale in (("si", True), ("no", False), ("non disponibile", False)):
        monkeypatch.setattr(ms, "_significato", lambda t, tema=None, d=detto: d if tema == "notte" else "sbagliato"); r = ms._serie(q); assert r["riconosciuto"] is vale and r["significato"] == detto
    monkeypatch.setattr(ms, "_significato", None); r = ms._serie("cosa è successo stanotte?"); assert ms._percorso("x", r)["tema"] == "bilancio" and "Bilancio della notte" in r["blocco"]
    assert ms._serie("che temperatura c'è stata stanotte?")["metrica"] == "temperatura"
