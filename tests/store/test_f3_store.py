"""Archivio in F3: contraddizioni, migrazione dello schema, serie dei sensori."""
from __future__ import annotations

import pytest

from euri_core.contracts import Evidence
from euri_core.evidence import LineageNode
from euri_core.precedence import Change
from euri_core.quality import Sample
from euri_home.store_series import HourlyRow, SeriesStore
from euri_home.store_sqlite import SQLiteMemoryStore

from .conftest import EXP, HOME, raw, remember, say


def test_even_the_user_can_be_wrong(home):
    t1 = say(home, "tizio", "la caldaia è stata installata nel 2015")
    t2 = say(home, "flora", "no, la caldaia l'abbiamo messa nel 2017")
    m = remember(home, "La caldaia è del 2015", actor="tizio", turn_ref=t1,
                 quote="installata nel 2015", modality="asserted")
    home.add_evidence(m, Evidence("turn", f"turn:{t2}", quote="messa nel 2017"), scope=HOME,
                      relation="contradicts")
    rec = home.get(m, scope=HOME)
    assert rec.modality == "probable" and rec.requires_verification


def test_estimates_and_model_output_do_not_overturn(home):
    home.register_source(LineageNode("sensor:base", None, True), scope=HOME)
    home.register_source(LineageNode("sensor:stima", "sensor:base", True, True), scope=HOME)
    t = say(home, "tizio", "ieri il contatore del gas segnava 1234")
    m = remember(home, "Lettura gas 1234", actor="tizio", turn_ref=t, quote="segnava 1234",
                 modality="asserted")
    home.add_evidence(m, Evidence("statistic", "sensor:stima", value=1200.0), scope=HOME,
                      relation="contradicts")
    dream = remember(home, "Il contatore segnava 1200", source="dream")
    home.add_evidence(m, Evidence("memory", f"memory:{dream}"), scope=HOME, relation="contradicts")
    assert home.get(m, scope=HOME).modality == "asserted"


def test_upgrade_from_schema_v1(tmp_path, clock):
    st = SQLiteMemoryStore.open(tmp_path, HOME, create=True, clock=clock)
    remember(st, "un ricordo della v1")
    st.close()
    conn = raw(st)
    for t in ("samples_raw", "samples_hourly", "attr_changes", "ha_changes", "entity_status",
              "readings", "ingest_checkpoints", "ingest_runs", "daily_reports"):
        conn.execute(f"DROP TABLE {t}")
    conn.execute("UPDATE meta SET value = '1' WHERE key = 'schema_version'")
    conn.close()
    again = SQLiteMemoryStore.open(tmp_path, HOME, clock=clock)
    try:
        assert again.audit(scope=HOME) == []
        assert again.search("ricordo", scope=HOME, limit=5)
        SeriesStore(again).ingest_batch(stream="raw", entity_id="sensor.x", until_ts=1.0,
                                        raw=[Sample(0.5, 1.0)], scope=HOME)
    finally:
        again.close()


def test_series_scope_and_idempotence(home, exp):
    s, e = SeriesStore(home), SeriesStore(exp)
    batch = dict(stream="raw", entity_id="sensor.p", until_ts=100.0,
                 raw=[Sample(10.0, 1.0), Sample(20.0, None)],
                 hourly=[HourlyRow(0.0, mean=5.0)], unit="W",
                 attrs=[(10.0, "temperature", "19.0")],
                 changes=[("c1", Change("climate.v", 10.0, "manuale", "x"), None)])
    s.ingest_batch(scope=HOME, **batch)
    s.ingest_batch(scope=HOME, **batch)                   # ripetere non duplica
    assert len(s.raw("sensor.p", 0, 100, scope=HOME)) == 2
    assert len(s.changes(0, 100, scope=HOME)) == 1
    assert e.raw("sensor.p", 0, 100, scope=EXP) == []      # nulla passa all'altro scope
    with pytest.raises(Exception):
        s.raw("sensor.p", 0, 100, scope=EXP)
    s.ingest_batch(stream="raw", entity_id="sensor.p", until_ts=50.0, scope=HOME)
    assert s.checkpoint("raw", "sensor.p", scope=HOME) == 100.0   # il checkpoint non arretra


def test_readings_are_checked_and_never_corrected(home):
    s = SeriesStore(home)
    _, ok = s.add_reading("gas", 1000.0, 1500.0, "m³", actor="tizio", max_per_day=25, scope=HOME)
    _, bad = s.add_reading("gas", 90000.0, 1400.0, "m³", actor="tizio", max_per_day=25,
                           scope=HOME)
    assert ok.status == "ok" and bad.status == "sospetta"
    assert [r.value for r in s.readings("gas", scope=HOME)] == [1500.0, 1400.0]


def test_purge_raw_keeps_hourly(home):
    s = SeriesStore(home)
    s.ingest_batch(stream="raw", entity_id="sensor.p", until_ts=10.0,
                   raw=[Sample(1.0, 1.0), Sample(5.0, 2.0)], hourly=[HourlyRow(0.0, mean=1.5)],
                   unit="W", scope=HOME)
    assert s.purge_raw(3.0, scope=HOME) == 1
    assert len(s.hourly("sensor.p", 0, 10, scope=HOME)) == 1
