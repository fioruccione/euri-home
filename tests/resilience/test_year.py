"""Crescita dell'archivio e prestazioni su un anno simulato (F3).

Volumi tarati sui dati reali del 17/12/2026: circa 10.500 campioni al giorno della
potenza di rete, 200 del clima, attributi delle valvole, medie orarie di tutti i
sensori del catalogo, interventi e qualche ricordo. Ogni notte si eliminano i
campioni grezzi oltre la conservazione (31 giorni), come in produzione.

Con ``EURI_F3_ANNO=1`` gira l'anno intero e scrive i risultati in ``EURI_F3_OUT``;
altrimenti 20 giorni, per tenere veloce la suite.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import json
import math
import os
import pathlib
import time

from euri_core.contracts import MemoryRecord, Provenance
from euri_core.ports import FrozenClock
from euri_core.precedence import Change
from euri_core.quality import Sample
from euri_core.scope import Scope
from euri_home.catalog import load_catalog
from euri_home.report import build
from euri_home.store_series import HourlyRow, SeriesStore
from euri_home.store_sqlite import SQLiteMemoryStore

HOME = Scope("home")
ROOT = pathlib.Path(__file__).resolve().parents[2]
FULL = os.environ.get("EURI_F3_ANNO") == "1"
DAYS = 365 if FULL else 20
START = dt.date(2026, 1, 1)
GRID_PER_DAY = 10_500


def _day_data(cat, d0: float, n: int):
    """Dati di un giorno, deterministici."""
    out = {}
    step = 86400.0 / GRID_PER_DAY
    out["sensor.contatore_rete_channel_1_potenza"] = [
        Sample(d0 + i * step, 500 + 400 * math.sin(i / 300) + (n % 7) * 10)
        for i in range(GRID_PER_DAY)]
    out["sensor.cucina_climatizzatore_potenza"] = [
        Sample(d0 + i * 432, 800.0 if 15 <= i <= 180 else 9.0) for i in range(200)]
    out["binary_sensor.caldaia_accesa_stima"] = [
        Sample(d0 + i * 2880, float(i % 2)) for i in range(30)]
    out["switch.caldaia_2_piano"] = [Sample(d0 + i * 4320, float(i % 2)) for i in range(20)]
    return out


def test_one_year(tmp_path):
    cat = load_catalog(ROOT / "config" / "sensors.esempio.yaml")
    cat = dataclasses.replace(cat, settings={**cat.settings})
    clock = FrozenClock(0.0, step=0.0)
    st = SQLiteMemoryStore.open(tmp_path, HOME, create=True, clock=clock)
    se = SeriesStore(st)
    stat_ents = [e for e in cat.entities if e.statistics]
    climates = [e for e in cat.entities if e.id.startswith("climate.")]
    retention = cat.settings["raw_retention_days"] * 86400.0
    times, sizes = [], {}
    tz = __import__("zoneinfo").ZoneInfo("Europe/Rome")
    t_all = time.perf_counter()
    total_hours = 0
    for n in range(DAYS):
        day = START + dt.timedelta(days=n)
        d0 = dt.datetime(day.year, day.month, day.day, tzinfo=tz).timestamp()
        nxt = day + dt.timedelta(days=1)
        d1 = dt.datetime(nxt.year, nxt.month, nxt.day, tzinfo=tz).timestamp()
        hours = round((d1 - d0) / 3600)                # 23 o 25 nei giorni del cambio d'ora
        total_hours += hours
        clock.t = d1 + 600
        t0 = time.perf_counter()
        for eid, samples in _day_data(cat, d0, n).items():
            se.ingest_batch(stream="raw", entity_id=eid, until_ts=d1, raw=samples, scope=HOME)
        for e in climates:
            attrs = [(d0 + i * 864, "temperature", json.dumps(19.0 + (i % 3) * 0.5))
                     for i in range(100)]
            attrs += [(d0 + i * 864 + 1, "current_temperature", json.dumps(20.0 + (i % 9) * 0.3))
                      for i in range(100)]
            se.ingest_batch(stream="raw", entity_id=e.id, until_ts=d1, attrs=attrs,
                            raw=[Sample(d0 + i * 1728, 1.0) for i in range(50)], scope=HOME)
        for e in stat_ents:
            rows = [HourlyRow(d0 + h * 3600, mean=10.0 + h, min=9.0, max=12.0 + h, state=None,
                              sum=None, change=0.5) for h in range(hours)]
            se.ingest_batch(stream="hourly", entity_id=e.id, until_ts=d1, hourly=rows,
                            unit=e.canonical_unit, scope=HOME)
        se.ingest_batch(stream="logbook", entity_id="*", until_ts=d1, scope=HOME, changes=[
            (f"c{n}_{i}", Change("automation.clima_sala_con_il_sole", d0 + i * 600,
                                 "automazione", "avviata: time pattern"), None)
            for i in range(140)])
        for k in range(5):
            st.save(MemoryRecord("", HOME, f"osservazione {n}-{k}: il clima è rimasto acceso "
                                 f"{k + n % 11} ore e il gas stimato è sceso",
                                 Provenance("analysis")), scope=HOME)
        se.purge_raw(d1 - retention, scope=HOME)
        times.append(time.perf_counter() - t0)
        if n + 1 in (31, 90, 180, 365) or n + 1 == DAYS:
            sizes[n + 1] = st.path.stat().st_size + (
                st.path.with_name(st.path.name + "-wal").stat().st_size
                if st.path.with_name(st.path.name + "-wal").exists() else 0)
    total = time.perf_counter() - t_all

    last = START + dt.timedelta(days=DAYS - 1)
    t0 = time.perf_counter()
    rep = build(se, cat, last, scope=HOME)
    t_report = time.perf_counter() - t0
    t0 = time.perf_counter()
    hits = st.search("clima gas acceso", scope=HOME, limit=20)
    t_search = time.perf_counter() - t0
    t0 = time.perf_counter()
    problems = st.audit(scope=HOME)
    t_audit = time.perf_counter() - t0
    counts = {t: st._conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
              for t in ("samples_raw", "samples_hourly", "attr_changes", "ha_changes", "memories")}
    st.close()
    final = st.path.stat().st_size
    result = {
        "giorni": DAYS, "tempo_totale_s": round(total, 1),
        "acquisizione_giorno_media_s": round(sum(times) / len(times), 3),
        "acquisizione_giorno_max_s": round(max(times), 3),
        "resoconto_s": round(t_report, 3), "ricerca_s": round(t_search, 4),
        "audit_s": round(t_audit, 2), "dimensioni_byte": sizes, "dimensione_finale_byte": final,
        "righe": counts, "copertura_rete_ultimo_giorno": json.loads(rep.data)["energia"]["facts"]
        .get("copertura_potenza"),
    }
    print(json.dumps(result, indent=1))
    if FULL and os.environ.get("EURI_F3_OUT"):
        pathlib.Path(os.environ["EURI_F3_OUT"]).write_text(json.dumps(result, indent=1) + "\n")

    assert problems == []
    assert hits
    # la conservazione tiene i grezzi entro 31 giorni + il giorno corrente
    max_raw_days = min(DAYS, 32)
    assert counts["samples_raw"] <= max_raw_days * (GRID_PER_DAY + 200 + 30 + 20 + 4 * 50)
    assert counts["samples_hourly"] == total_hours * len(stat_ents)
    assert t_report < 5.0 and max(times) < 10.0
    if FULL:
        assert final < 400 * 1024 * 1024
