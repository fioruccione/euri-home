"""Acquisizione (F3): completezza, idempotenza, interruzioni di HA, unita', origini."""
from __future__ import annotations

import dataclasses
import pathlib

import pytest

from euri_core.ports import FrozenClock
from euri_core.scope import Scope
from euri_home.catalog import load_catalog
from euri_home.ingest import Ingestor
from euri_home.store_series import SeriesStore
from euri_home.store_sqlite import SQLiteMemoryStore

from ..fakeha import FakeHA

HOME = Scope("home")
CATALOG = pathlib.Path(__file__).resolve().parents[2] / "config" / "sensors.esempio.yaml"
NOW = 1797508800.0            # 17/12/2026 13:00 ora di Roma
DATA_TABLES = ("samples_raw", "samples_hourly", "attr_changes", "ha_changes")


def catalog(**settings):
    cat = load_catalog(CATALOG)
    return dataclasses.replace(cat, settings={**cat.settings, "raw_backfill_days": 2,
                                              "statistics_backfill_days": 3, **settings})


def open_store(path, t=NOW):
    pathlib.Path(path).mkdir(parents=True, exist_ok=True)
    st = SQLiteMemoryStore.open(path, HOME, create=True, clock=FrozenClock(t, step=0.0))
    return st, SeriesStore(st)


def dump(st) -> dict:
    return {t: st._conn.execute(f"SELECT * FROM {t} ORDER BY 1, 2, 3, 4").fetchall()
            for t in DATA_TABLES}


def run(series, ha, cat=None, t=NOW):
    cat = cat or catalog()
    return Ingestor(ha, series, cat, clock=FrozenClock(t, step=0.0)).run(scope=HOME)


def test_full_run_and_idempotence(tmp_path):
    st, se = open_store(tmp_path)
    rep = run(se, FakeHA())
    assert rep.status == "ok" and not rep.errors
    first = dump(st)
    assert len(first["samples_raw"]) > 1000 and len(first["samples_hourly"]) > 100
    assert se.checkpoint("raw", "sensor.contatore_rete_channel_1_potenza", scope=HOME) == NOW
    rep2 = run(se, FakeHA())                           # stesso istante: niente di nuovo
    assert rep2.status == "ok" and dump(st) == first
    assert st.audit(scope=HOME) == []
    st.close()


@pytest.mark.parametrize("fail_after", [1, 3, 7, 15, 40])
def test_interruptions_converge_to_the_same_data(tmp_path, fail_after):
    ref, ref_se = open_store(tmp_path / "ref")
    run(ref_se, FakeHA())
    st, se = open_store(tmp_path / "int")
    rep = run(se, FakeHA(fail_after=fail_after))
    assert rep.status in ("parziale", "fallito")
    assert st.audit(scope=HOME) == []                  # coerente anche a meta'
    rep2 = run(se, FakeHA())
    assert rep2.status == "ok"
    assert dump(st) == dump(ref)
    ref.close(), st.close()


def test_ha_down_at_start_writes_nothing(tmp_path):
    st, se = open_store(tmp_path)
    rep = run(se, FakeHA(down=True))
    assert rep.status == "fallito"
    assert all(v == [] for v in dump(st).values())
    status = st._conn.execute("SELECT status FROM ingest_runs").fetchall()
    assert status == [("fallito",)]
    st.close()


def test_resume_after_a_gap_in_time(tmp_path):
    st, se = open_store(tmp_path)
    run(se, FakeHA(), t=NOW - 86400)
    run(se, FakeHA(), t=NOW)
    ref, ref_se = open_store(tmp_path / "ref")
    run(ref_se, FakeHA(), catalog(raw_backfill_days=3, statistics_backfill_days=4))
    got = st._conn.execute("SELECT count(*) FROM samples_raw WHERE ts >= ?",
                           (NOW - 2 * 86400,)).fetchone()
    exp = ref._conn.execute("SELECT count(*) FROM samples_raw WHERE ts >= ?",
                            (NOW - 2 * 86400,)).fetchone()
    assert got == exp
    st.close(), ref.close()


def test_units_are_converted_or_refused(tmp_path):
    st, se = open_store(tmp_path)
    run(se, FakeHA(units={"clima": "kW", "prese": "kW"}))
    vals = [v for (v,) in st._conn.execute(
        "SELECT value FROM samples_raw WHERE entity_id = 'sensor.cucina_climatizzatore_potenza'")]
    assert max(vals) == pytest.approx(800.0)            # kW -> W
    prese = st._conn.execute("SELECT max(mean) FROM samples_hourly WHERE entity_id ="
                             " 'sensor.contatore_linea_prese_potenza_di_fase_a'").fetchone()[0]
    assert prese == pytest.approx(250.0)
    st.close()
    st2, se2 = open_store(tmp_path / "b")
    rep = run(se2, FakeHA(units={"clima": "kVA"}))
    assert rep.unit_issues["sensor.cucina_climatizzatore_potenza"] > 0
    assert st2._conn.execute("SELECT count(*) FROM samples_raw WHERE entity_id ="
                             " 'sensor.cucina_climatizzatore_potenza' AND value IS NOT NULL"
                             ).fetchone() == (0,)
    st2.close()


def test_origins_reconnections_and_setpoints(tmp_path):
    t = NOW - 3600
    lb = [
        {"entity_id": "switch.cucina_climatizzatore", "state": "off", "when": t,
         "context_user_id": "u-flora"},
        {"entity_id": "switch.cucina_climatizzatore", "state": "on", "when": t + 100,
         "context_event_type": "automation_triggered"},
        {"entity_id": "switch.caldaia_2_piano", "state": "unavailable", "when": t + 200},
        {"entity_id": "switch.caldaia_2_piano", "state": "off", "when": t + 230},
        {"entity_id": "switch.cucina_climatizzatore", "state": "off", "when": t + 300},
        {"entity_id": "automation.clima_sala_con_il_sole", "source": "time pattern",
         "when": t + 400, "domain": "automation", "context_id": "x"},
        {"entity_id": "sensor.non_seguito", "state": "3", "when": t + 500},
    ]
    sp = [(t + 402, "climate.valvola_corridoio", 18.0), (t + 900, "climate.valvola_corridoio",
                                                         17.5)]
    st, se = open_store(tmp_path)
    run(se, FakeHA(logbook_extra=lb, setpoint_changes=sp))
    got = [(c.entity_id, c.origin, c.what) for c in se.changes(t - 1, NOW, scope=HOME)]
    assert ("switch.cucina_climatizzatore", "manuale", "stato: off") in got
    assert ("switch.cucina_climatizzatore", "automazione", "stato: on") in got
    assert ("switch.cucina_climatizzatore", "dispositivo", "stato: off") in got
    assert not any(e == "switch.caldaia_2_piano" for e, _, _ in got)   # riconnessione
    assert not any(e == "sensor.non_seguito" for e, _, _ in got)
    # un'automazione non dichiarata partita 2 s prima non basta: nel dubbio, persona
    assert ("climate.valvola_corridoio", "sconosciuta", "setpoint 19.0 -> 18.0") in got
    assert ("climate.valvola_corridoio", "sconosciuta", "setpoint 18.0 -> 17.5") in got
    st.close()
    # dichiarata nel catalogo come automazione che comanda la valvola: allora si'
    cat = catalog()
    cat = dataclasses.replace(cat, entities=tuple(
        dataclasses.replace(e, set_by=("automation.clima_sala_con_il_sole",))
        if e.id == "climate.valvola_corridoio" else e for e in cat.entities))
    st, se = open_store(tmp_path / "dichiarata")
    run(se, FakeHA(logbook_extra=lb, setpoint_changes=sp), cat)
    got = [(c.entity_id, c.origin, c.what) for c in se.changes(t - 1, NOW, scope=HOME)]
    assert ("climate.valvola_corridoio", "automazione", "setpoint 19.0 -> 18.0") in got
    assert ("climate.valvola_corridoio", "sconosciuta", "setpoint 18.0 -> 17.5") in got
    st.close()


def test_set_by_is_validated(tmp_path):
    import yaml
    from euri_home.catalog import CatalogError
    data = yaml.safe_load(CATALOG.read_text())
    for e in data["entities"]:
        if e["id"] == "climate.valvola_corridoio":
            e["set_by"] = ["light.cucina"]
    bad = tmp_path / "c.yaml"
    bad.write_text(yaml.safe_dump(data, allow_unicode=True))
    with pytest.raises(CatalogError):
        load_catalog(bad)


def test_raw_retention(tmp_path):
    st, se = open_store(tmp_path)
    run(se, FakeHA(), catalog(raw_backfill_days=3, raw_retention_days=1))
    oldest = st._conn.execute("SELECT min(ts) FROM samples_raw").fetchone()[0]
    assert oldest >= NOW - 86400
    assert st._conn.execute("SELECT min(start_ts) FROM samples_hourly").fetchone()[0] < NOW - 2 * 86400
    st.close()


def test_un_sensore_che_non_risponde_niente_si_vede(tmp_path):
    """Il nome sbagliato di un sensore non da' errori in Home Assistant: torna vuoto, e va detto."""
    st, se = open_store(tmp_path)
    cat = catalog()
    finto = dataclasses.replace(next(e for e in cat.entities if e.statistics and e.raw), id="sensor.scritto_male", role="finto")
    rep = run(se, FakeHA(), dataclasses.replace(cat, entities=(*cat.entities, finto)))
    assert "sensor.scritto_male" in rep.senza_dati
    assert "sensor.contatore_rete_channel_1_potenza" not in rep.senza_dati
    st.close()
