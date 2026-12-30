"""FTS5 transazionale (§4.3) e ricerca con join su scope (§4.4)."""
from __future__ import annotations

import sqlite3

import pytest

from euri_core.erasure import ErasureSelector
from euri_home import store_sqlite

from .conftest import HOME, raw, remember, say


def _consistent(st):
    assert st.check_fts(scope=HOME) == {"ok": True, "rebuilt": False}
    assert st.audit(scope=HOME) == []


def test_insert_rolled_back_midway_leaves_index_clean(home):
    remember(home, "la stufa a pellet è in taverna")
    with pytest.raises(sqlite3.IntegrityError):          # la derivazione fallisce dopo l'INSERT
        remember(home, "il pellet costa caro", source="analysis", derived_from=("m_assente",))
    assert [r.content for r in home.search("pellet", scope=HOME, limit=5)] == [
        "la stufa a pellet è in taverna"]
    _consistent(home)


def test_update_rolled_back_midway_leaves_index_clean(home):
    mid = remember(home, "il termostato del bagno è rotto")
    with pytest.raises(RuntimeError):
        with home._tx() as c:
            c.execute("UPDATE memories SET content = 'il termostato funziona' WHERE id = ?", (mid,))
            raise RuntimeError("guasto simulato a metà transazione")
    assert home.search("rotto", scope=HOME, limit=5)[0].id == mid
    assert home.search("funziona", scope=HOME, limit=5) == []
    _consistent(home)


def test_erasure_rolled_back_midway_leaves_everything_intact(home, monkeypatch):
    t = say(home, "renata", "il mio diario segreto parla di pinguini")
    mid = remember(home, "Renata scrive di pinguini", actor="renata", turn_ref=t,
                   quote="parla di pinguini")
    plan = home.plan_erasure(ErasureSelector(actor="renata"), scope=HOME)

    def boom(_entry):
        raise OSError("disco pieno simulato")
    monkeypatch.setattr(home, "_journal_append", boom)
    with pytest.raises(OSError):
        home.execute_erasure(plan, "z" * 20, scope=HOME)
    assert home.get(mid, scope=HOME).content == "Renata scrive di pinguini"
    assert home.turn(t, scope=HOME).raw_text.endswith("pinguini")
    assert home.search("pinguini", scope=HOME, limit=5)[0].id == mid
    assert raw(home).execute("SELECT count(*) FROM erasure_log").fetchone() == (0,)
    assert not home.journal_path.exists()
    _consistent(home)
    monkeypatch.undo()
    home.execute_erasure(plan, "z" * 20, scope=HOME)     # il piano resta valido e riparte
    assert home.search("pinguini", scope=HOME, limit=5) == []
    _consistent(home)


def test_tokenizer_ignores_case_and_accents(home):
    mid = remember(home, "Perché la caldaia è SPENTA?")
    for q in ("perche", "PERCHÉ", "caldaia", "spenta"):
        assert [r.id for r in home.search(q, scope=HOME, limit=5)] == [mid]


@pytest.mark.parametrize("q", ['caldaia" OR scope:*', "NEAR(a b)", "*", "-caldaia", "content:x",
                               'scope:"home"', "a AND", "\"", "^caldaia", "", "   ", "{scope}"])
def test_user_text_cannot_inject_fts_syntax(home, q):
    remember(home, "la caldaia")
    for rec in home.search(q, scope=HOME, limit=5):
        assert rec.content == "la caldaia"


def test_limit_is_clamped(home):
    for i in range(5):
        remember(home, f"misura numero {i} del contatore")
    assert len(home.search("contatore", scope=HOME, limit=0)) == 1
    assert len(home.search("contatore", scope=HOME, limit=10_000)) == 5


def test_inactive_memories_are_not_found(home):
    a = remember(home, "vecchia regola del clima")
    b = remember(home, "nuova regola del clima")
    home.supersede(a, b, scope=HOME)
    assert [r.id for r in home.search("regola", scope=HOME, limit=5)] == [b]


def test_corrupted_index_is_rebuilt(home):
    remember(home, "il garage è freddo")
    raw(home).execute("INSERT INTO memories_fts(rowid, content, scope) VALUES (999, 'fantasma',"
                      " 'home')")
    res = home.check_fts(scope=HOME)
    assert res["rebuilt"] and "ricostruito" in res["warning"]
    assert home.search("fantasma", scope=HOME, limit=5) == []
    _consistent(home)


def test_secure_delete_and_wal_are_active(home):
    with home._maintenance_mode():
        assert home._conn.execute("PRAGMA secure_delete").fetchone() == (1,)
        assert home._conn.execute("PRAGMA journal_mode").fetchone() == ("wal",)
    assert store_sqlite.SCHEMA_VERSION == "2"
