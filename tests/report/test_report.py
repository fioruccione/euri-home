"""Resoconto giornaliero (F3): valori, determinismo, riproducibilita', cambio d'ora."""
from __future__ import annotations

import ast
import dataclasses
import datetime as dt
import json
import os
import pathlib
import shutil
import subprocess
import sys

import pytest

from euri_core.knowledge import check_report_language
from euri_core.ports import FrozenClock
from euri_core.scope import Scope
from euri_home.analyses import day_window
from euri_home.catalog import load_catalog
from euri_home.ingest import Ingestor
from euri_home.report import REPORT_VERSION, build, build_and_save
from euri_home.store_series import SeriesStore
from euri_home.store_sqlite import SQLiteMemoryStore

from ..fakeha import FakeHA

HOME = Scope("home")
ROOT = pathlib.Path(__file__).resolve().parents[2]
CATALOG = ROOT / "config" / "sensors.esempio.yaml"
NOW = dt.datetime(2026, 12, 18, 3, 0, tzinfo=dt.timezone.utc).timestamp()
DAY = dt.date(2026, 12, 16)


def catalog():
    cat = load_catalog(CATALOG)
    return dataclasses.replace(cat, settings={**cat.settings, "raw_backfill_days": 3,
                                              "statistics_backfill_days": 3})


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    d = tmp_path_factory.mktemp("rep")
    lb = [{"entity_id": "automation.anti_distacco_contatore", "source": "numeric state",
           "when": dt.datetime(2026, 12, 16, 8, 34, 59).timestamp(), "domain": "automation"}]
    sp = [(dt.datetime(2026, 12, 16, 6, 1, 0).timestamp(), "climate.valvola_corridoio", 18.5),
          (dt.datetime(2026, 12, 16, 6, 1, 20).timestamp(), "climate.valvola_corridoio", 18.0)]
    st = SQLiteMemoryStore.open(d, HOME, create=True, clock=FrozenClock(NOW, step=0.0))
    se = SeriesStore(st)
    Ingestor(FakeHA(logbook_extra=lb, setpoint_changes=sp), se, catalog(),
             clock=FrozenClock(NOW, step=0.0)).run(scope=HOME)
    se.add_reading("gas", dt.datetime(2026, 12, 16, 20, 0).timestamp(), 1234.5, "m³",
                   actor="tizio", max_per_day=25, scope=HOME)
    st.close()
    return d


def _report(d, day=DAY):
    st = SQLiteMemoryStore.open(d, HOME, clock=FrozenClock(NOW, step=0.0))
    try:
        return build(SeriesStore(st), catalog(), day, scope=HOME)
    finally:
        st.close()


def test_values(db):
    rep = _report(db)
    data = json.loads(rep.data)
    q = {x["nome"]: x for x in data["energia"]["quantities"]}
    assert q["Prelievo dalla rete"]["valore"] == pytest.approx(0.7 * 24)
    assert q["Prelievo dalla rete"]["calcolo"] == "completo"
    assert q["Prelievo dalla rete"]["natura"] == "measured"
    c = {x["nome"]: x for x in data["clima"]["quantities"]}
    assert c["Energia del climatizzatore"]["valore"] == pytest.approx(15.5 * 0.8 + 8.5 * 0.009)
    assert c["Energia del climatizzatore"]["natura"] == "calculated"
    assert data["clima"]["facts"]["cicli"] == 1
    assert data["clima"]["facts"]["ore_acceso"] == pytest.approx(15.5)
    g = {x["nome"]: x for x in data["gas"]["quantities"]}
    assert g["Gas consumato (stima)"]["valore"] == pytest.approx(0.6 * 4)
    assert g["Gas consumato (stima)"]["natura"] == "estimated"
    assert g["Costo del gas (stima)"]["valore"] == pytest.approx(0.6 * 4 * 1.343)
    assert data["energia"]["facts"]["anti_distacco"] == 1
    assert "08:34" in rep.body and "Lettura del contatore alle 20:00: 1.234,500 m³" in rep.body
    assert "setpoint 19,0 → 18,0 °C" in rep.body                  # due pressioni, un intervento
    assert check_report_language(rep.body, []) == []


def test_same_data_same_bytes(db):
    a, b = _report(db), _report(db)
    assert a.body == b.body and a.data == b.data and a.content_hash == b.content_hash


def test_reproducible_in_another_process_timezone_and_locale(db, tmp_path):
    here = _report(db)
    copy = tmp_path / "copia"
    copy.mkdir()
    shutil.copy(db / "home.db", copy / "home.db")
    script = (
        "import sys, dataclasses, datetime as dt\n"
        "from euri_core.ports import FrozenClock\n"
        "from euri_core.scope import Scope\n"
        "from euri_home.catalog import load_catalog\n"
        "from euri_home.report import build\n"
        "from euri_home.store_series import SeriesStore\n"
        "from euri_home.store_sqlite import SQLiteMemoryStore\n"
        "cat = load_catalog(sys.argv[2])\n"
        "cat = dataclasses.replace(cat, settings={**cat.settings, 'raw_backfill_days': 3,"
        " 'statistics_backfill_days': 3})\n"
        "st = SQLiteMemoryStore.open(sys.argv[1], Scope('home'), clock=FrozenClock(0.0))\n"
        "r = build(SeriesStore(st), cat, dt.date(2026, 12, 16), scope=Scope('home'))\n"
        "print(r.content_hash)\n")
    env = {**os.environ, "TZ": "America/New_York", "LANG": "C", "LC_ALL": "C",
           "PYTHONHASHSEED": "12345", "PYTHONPATH": str(ROOT)}
    out = subprocess.run([sys.executable, "-c", script, str(copy), str(CATALOG)], env=env,
                         capture_output=True, text=True, check=True, cwd=str(ROOT))
    assert out.stdout.strip() == here.content_hash


def test_saved_report_matches(db, tmp_path):
    d = tmp_path / "s"
    shutil.copytree(db, d)
    st = SQLiteMemoryStore.open(d, HOME, clock=FrozenClock(NOW))
    try:
        se = SeriesStore(st)
        rep = build_and_save(se, catalog(), DAY, scope=HOME)
        saved = se.report(DAY.isoformat(), REPORT_VERSION, scope=HOME)
        assert saved[1] == rep.content_hash and saved[2] == rep.body
    finally:
        st.close()


@pytest.mark.parametrize("day,hours", [(dt.date(2026, 3, 29), 23), (dt.date(2026, 10, 25), 25),
                                       (dt.date(2026, 12, 16), 24)])
def test_dst_days(day, hours):
    assert day_window(day, "Europe/Rome").hours == hours


def test_incomplete_day_is_declared(db):
    rep = _report(db, dt.date(2026, 12, 18))                 # giorno appena iniziato
    assert "almeno" in rep.body or "n.d." in rep.body
    assert "Giornata incompleta" in rep.body


def test_report_code_never_touches_model_network_or_clock():
    files = [ROOT / "euri_home" / "report.py", *sorted((ROOT / "euri_home" / "analyses").glob("*.py"))]
    banned_mod = {"euri_home.ha", "euri_home.ingest", "urllib", "socket", "websockets", "time",
                  "random", "uuid", "secrets"}
    problems = []
    for f in files:
        tree = ast.parse(f.read_text())
        for node in ast.walk(tree):
            mods = []
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                mods = [("." * node.level) + (node.module or "")]
                if any(a.name in ("LLMClient", "SYSTEM_CLOCK", "SystemClock") for a in node.names):
                    problems.append(f"{f.name}: importa {node.names[0].name}")
            for m in mods:
                if m.lstrip(".") in banned_mod or m.startswith("..ha") or m in (".ingest", "..ingest"):
                    problems.append(f"{f.name}: import {m}")
            if isinstance(node, ast.Attribute) and node.attr in ("now", "today", "utcnow", "time") \
                    and isinstance(node.value, ast.Name) and node.value.id in ("datetime", "date", "_dt", "dt", "time"):
                problems.append(f"{f.name}:{node.lineno} {node.value.id}.{node.attr}")
    assert not problems, problems


def test_manual_change_overridden_by_automation():
    """Caso reale del 19/12/2026: 20 -> 21 alle 19:59:59 (origine non registrata), poi
    un'automazione a orario lo riporta a 19 alle 20:00:00-01, mezzo grado alla volta."""
    from euri_home.analyses.valves import _merge_manual, merge_bursts
    t = 1000.0
    pts = [(t, 20.5, 20.0, "persona"), (t, 21.0, 20.5, "persona"),
           (t + 1, 20.5, 21.0, "automazione"), (t + 2, 20.0, 20.5, "automazione"),
           (t + 2, 19.5, 20.0, "automazione"), (t + 2, 19.0, 19.5, "automazione")]
    assert merge_bursts(pts) == [(t, 21.0, "persona"), (t + 1, 19.0, "automazione")]
    assert merge_bursts([(t, 20.5, 20.0), (t + 5, 21.0, 20.5)]) == [(t, 21.0, None)]
    manual = [{"ora": "19:59", "ts": t, "id": "climate.x", "cosa": "setpoint 20.0 -> 20.5",
               "origine": "sconosciuta"},
              {"ora": "19:59", "ts": t, "id": "climate.x", "cosa": "setpoint 20.5 -> 21.0",
               "origine": "sconosciuta"}]
    auto = [(t + 1, "climate.x", 20.5), (t + 2, "climate.x", 20.0), (t + 2, "climate.x", 19.5),
            (t + 2, "climate.x", 19.0), (t + 3000, "climate.x", 22.0), (t + 1, "climate.y", 5.0)]
    out = _merge_manual(manual, auto, lambda ts: "20:00")
    assert len(out) == 1
    assert out[0]["cosa"] == ("setpoint 20,0 → 21,0 °C; alle 20:00 un'automazione lo ha"
                              " riportato a 19,0 °C")
    # senza automazioni dopo, nessuna nota
    assert _merge_manual(manual)[0]["cosa"] == "setpoint 20,0 → 21,0 °C"


def test_closed_day_is_stable_after_more_ingests(db, tmp_path):
    """Una giornata chiusa non cambia (nemmeno l'hash degli ingressi) quando le
    acquisizioni successive fanno avanzare i checkpoint (caso reale del 20/12/2026)."""
    d = tmp_path / "avanti"
    shutil.copytree(db, d)
    before = _report(d)
    later = NOW + 7 * 3600
    # u=10_000: id diversi da quelli del primo giro (l'orologio finto li numera da 0)
    st = SQLiteMemoryStore.open(d, HOME, clock=FrozenClock(later, 10_000, step=0.0))
    try:
        Ingestor(FakeHA(), SeriesStore(st), catalog(), clock=FrozenClock(later, step=0.0)
                 ).run(scope=HOME)
    finally:
        st.close()
    after = _report(d)
    assert (after.input_hash, after.content_hash) == (before.input_hash, before.content_hash)
