"""Interruzione improvvisa del processo (SIGKILL) durante le transazioni SQLite (F3).

Il processo figlio viene ucciso senza preavviso: niente ``finally``, niente chiusura.
Alla riapertura l'archivio deve essere integro, senza transazioni a meta', con i
checkpoint coerenti con i dati e con le cancellazioni completate.
"""
from __future__ import annotations

import os
import pathlib
import signal
import subprocess
import sys
import time

import pytest

from euri_core.ports import FrozenClock
from euri_core.scope import Scope
from euri_home.store_series import SeriesStore
from euri_home.store_sqlite import SQLiteMemoryStore

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="SIGKILL")
HOME = Scope("home")
ROOT = pathlib.Path(__file__).resolve().parents[2]
BATCH = 2000

CHILD = r'''
import os, signal, sys
from euri_core.ports import FrozenClock
from euri_core.quality import Sample
from euri_core.scope import Scope
from euri_core.contracts import Turn, MemoryRecord, Provenance, Evidence
from euri_core.erasure import ErasureSelector
from euri_home.store_series import SeriesStore
from euri_home.store_sqlite import SQLiteMemoryStore
H = Scope("home"); BATCH = %d
d, mode = sys.argv[1], sys.argv[2]
st = SQLiteMemoryStore.open(d, H, create=True, clock=FrozenClock(1000.0))
se = SeriesStore(st)
def batch(i):
    se.ingest_batch(stream="raw", entity_id="sensor.p", until_ts=(i + 1) * BATCH, scope=H,
                    raw=[Sample(float(t), float(t %% 997)) for t in range(i * BATCH, (i + 1) * BATCH)])
if mode == "mid_tx":
    for i in range(3):
        batch(i)
    with st._tx() as c:
        c.executemany("INSERT INTO samples_raw(entity_id, scope, ts, value) VALUES (?,?,?,?)",
                      [("sensor.p", "home", float(t), 1.0) for t in range(10**6, 10**6 + 50000)])
        c.execute("UPDATE ingest_checkpoints SET until_ts = 9e9")
        os.kill(os.getpid(), signal.SIGKILL)
elif mode == "loop":
    cp = se.checkpoint("raw", "sensor.p", scope=H) or 0
    i = int(cp // BATCH)
    batch(i); print("pronto", flush=True); i += 1
    while True:
        batch(i); i += 1
elif mode in ("erase_before_commit", "erase_before_vacuum"):
    t = st.append_turn(Turn("", H, "user", "renata", "il codice del lucchetto e' quarzo-nove", 0.0), scope=H)
    st.save(MemoryRecord("", H, "Lucchetto: quarzo-nove", Provenance("user", "renata", t),
                         evidence=(Evidence("turn", "turn:" + t, quote="lucchetto e' quarzo-nove"),)), scope=H)
    plan = st.plan_erasure(ErasureSelector(actor="renata"), scope=H)
    if mode == "erase_before_commit":
        orig = st._journal_append
        def append_and_die(entry):
            orig(entry); os.kill(os.getpid(), signal.SIGKILL)
        st._journal_append = append_and_die
    else:
        st._physical_cleanup = lambda: os.kill(os.getpid(), signal.SIGKILL)
    st.execute_erasure(plan, "autorizzazione-crash-01", scope=H)
''' % BATCH


def child(d, mode, **kw):
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    return subprocess.Popen([sys.executable, "-c", CHILD, str(d), mode], env=env, cwd=str(ROOT),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **kw)


def reopen(d):
    return SQLiteMemoryStore.open(d, HOME, clock=FrozenClock(5000.0))


def _check_series(st):
    se = SeriesStore(st)
    cp = se.checkpoint("raw", "sensor.p", scope=HOME)
    n, mx = st._conn.execute("SELECT count(*), max(ts) FROM samples_raw").fetchone()
    assert cp is not None and cp % BATCH == 0
    assert n == cp and mx == cp - 1                  # niente oltre il checkpoint, niente buchi
    assert st.audit(scope=HOME) == []
    return cp


def test_kill_in_the_middle_of_a_transaction(tmp_path):
    p = child(tmp_path, "mid_tx")
    p.wait(timeout=60)
    assert p.returncode == -signal.SIGKILL
    st = reopen(tmp_path)
    try:
        assert _check_series(st) == 3 * BATCH       # la transazione a meta' non c'e'
    finally:
        st.close()


def test_repeated_kills_during_ingest_resume_cleanly(tmp_path):
    last = 0
    for delay in (0.02, 0.15, 0.05, 0.3, 0.01, 0.2, 0.08, 0.4):
        p = child(tmp_path, "loop")
        assert p.stdout.readline().strip() == "pronto"
        time.sleep(delay)
        p.send_signal(signal.SIGKILL)
        p.wait(timeout=60)
        st = reopen(tmp_path)
        try:
            cp = _check_series(st)
            assert cp > last                          # ogni giro e' ripartito e ha aggiunto dati
            last = cp
        finally:
            st.close()


@pytest.mark.parametrize("mode", ["erase_before_commit", "erase_before_vacuum"])
def test_kill_during_erasure(tmp_path, mode):
    p = child(tmp_path, mode)
    p.wait(timeout=60)
    assert p.returncode == -signal.SIGKILL, p.stderr.read()
    st = reopen(tmp_path)
    try:
        rows = st._conn.execute("SELECT status, content FROM memories").fetchall()
        assert rows == [("erased", "")]
        assert st._conn.execute("SELECT raw_text FROM turns").fetchall() == [("[rimosso]",)]
        assert st.audit(scope=HOME) == []
    finally:
        st.close()
    for f in tmp_path.iterdir():
        if f.name.startswith("home"):
            assert b"quarzo" not in f.read_bytes(), f.name
