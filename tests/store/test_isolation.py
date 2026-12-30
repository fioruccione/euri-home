"""Isolamento dello scope (§5): test comportamentali, non solo AST.

Due archivi (``home`` e ``home:experiment_x``) nella stessa cartella, popolati con
contenuti marcati e con id volutamente uguali. Si chiamano tutti i metodi pubblici
con tutte le combinazioni di id e scope e si verifica che nulla attraversi il confine.
"""
from __future__ import annotations

import shutil
import sqlite3

import pytest

from euri_core.contracts import Evidence, MemoryRecord, Provenance, Turn
from euri_core.erasure import ErasureSelector
from euri_core.evidence import LineageNode
from euri_core.scope import Scope, ScopeViolation
from euri_home.store_sqlite import EvidenceRejected, SQLiteMemoryStore

from .conftest import EXP, HOME, T0, raw, remember, say

MARK = {HOME: "segnocasa", EXP: "segnoesperimento"}


@pytest.fixture
def pair(home, exp):
    data = {}
    for st in (home, exp):
        sc = st.scope
        t = st.append_turn(Turn("t_same", sc, "user", "tizio", f"frase {MARK[sc]} del turno", 0.0),
                           scope=sc)
        st.register_source(LineageNode("sensor:sensor.same", None, True), scope=sc)
        st.save(MemoryRecord("m_same", sc, f"ricordo {MARK[sc]} con lo stesso id",
                             Provenance("user", "tizio", t),
                             evidence=(Evidence("turn", f"turn:{t}", quote=f"frase {MARK[sc]}"),)),
                scope=sc)
        own = remember(st, f"ricordo proprio {MARK[sc]}")
        solo = st.append_turn(Turn(f"t_solo_{MARK[sc]}", sc, "user", "tizio", "solo qui", 0.0), scope=sc)
        data[sc] = {"turn": t, "own": own, "solo": solo}
    return home, exp, data


def _all_calls(st, sc, ids):
    """Ogni metodo pubblico, con lo scope dato e gli id dell'altro archivio."""
    rec = MemoryRecord("m_new", sc, "nuovo", Provenance("user"))
    return {
        "save": lambda: st.save(rec, scope=sc),
        "get": lambda: st.get(ids["own"], scope=sc),
        "search": lambda: st.search("ricordo", scope=sc, limit=10),
        "by_timerange": lambda: st.by_timerange(0, T0 * 2, scope=sc),
        "supersede": lambda: st.supersede("m_same", ids["own"], scope=sc),
        "quarantine": lambda: st.quarantine([ids["own"]], "x", scope=sc),
        "add_evidence": lambda: st.add_evidence(
            "m_same", Evidence("turn", f"turn:{ids['turn']}", quote="frase"), scope=sc),
        "append_turn": lambda: st.append_turn(Turn("", sc, "user", "x", "testo", 0.0), scope=sc),
        "turn": lambda: st.turn(ids["turn"], scope=sc),
        "plan_erasure": lambda: st.plan_erasure(ErasureSelector(memory_ids=(ids["own"],)), scope=sc),
        "register_source": lambda: st.register_source(LineageNode("sensor:z", None, True), scope=sc),
        "promote": lambda: st.promote("m_same", scope=sc),
        "expire_due": lambda: st.expire_due(scope=sc),
        "check_fts": lambda: st.check_fts(scope=sc),
        "audit": lambda: st.audit(scope=sc),
    }


@pytest.mark.parametrize("method", list(_all_calls(None, HOME, {"own": "", "turn": ""})))
def test_wrong_scope_is_refused_before_touching_db(pair, method):
    home, exp, data = pair

    def dump():
        return ["\n".join(raw(st).iterdump()) for st in (home, exp)]
    before = dump()
    for st, other in ((home, EXP), (exp, HOME)):
        with pytest.raises(ScopeViolation):
            _all_calls(st, other, data[other])[method]()
        with pytest.raises(ScopeViolation):
            _all_calls(st, "home", data[other])[method]()        # stringa, non Scope
    assert dump() == before


def test_record_scope_must_match_argument(pair):
    home, _, _ = pair
    with pytest.raises(ScopeViolation):
        home.save(MemoryRecord("", EXP, "x", Provenance("user")), scope=HOME)
    with pytest.raises(ScopeViolation):
        home.append_turn(Turn("", EXP, "user", "x", "y", 0.0), scope=HOME)


def test_same_ids_never_mix(pair):
    home, exp, _ = pair
    assert MARK[HOME] in home.get("m_same", scope=HOME).content
    assert MARK[EXP] in exp.get("m_same", scope=EXP).content
    assert MARK[HOME] in home.turn("t_same", scope=HOME).raw_text
    assert MARK[EXP] in exp.turn("t_same", scope=EXP).raw_text


def test_no_data_of_the_other_scope_ever_comes_out(pair):
    home, exp, data = pair
    for st, sc, other in ((home, HOME, EXP), (exp, EXP, HOME)):
        foreign = MARK[other]
        outputs = []
        outputs += st.search(foreign, scope=sc, limit=50)
        outputs += st.search("ricordo", scope=sc, limit=50)
        outputs += st.by_timerange(0, T0 * 2, scope=sc)
        assert st.get(data[other]["own"], scope=sc) is None
        assert st.turn(data[sc]["solo"], scope=sc).raw_text == "solo qui"
        assert st.turn(data[other]["solo"], scope=sc) is None          # esiste davvero, ma di la'
        for rec in outputs:
            assert rec.scope == sc and foreign not in rec.content
        assert all(foreign not in r.content for r in outputs)


def test_cross_scope_references_fail(pair):
    home, exp, data = pair
    other = data[EXP]
    assert home.supersede("m_same", other["own"], scope=HOME) is False
    with pytest.raises(LookupError):
        home.add_evidence(other["own"], Evidence("user_confirmation", "turn:t_same"), scope=HOME)
    with pytest.raises(EvidenceRejected):
        home.add_evidence("m_same", Evidence("memory", f"memory:{other['own']}"), scope=HOME)
    with pytest.raises(sqlite3.IntegrityError):
        remember(home, "derivata dall'altro scope", source="analysis",
                 derived_from=(other["own"],))
    home.quarantine([other["own"]], "x", scope=HOME)
    assert exp.get(other["own"], scope=EXP).status == "active"
    plan = home.plan_erasure(ErasureSelector(memory_ids=(other["own"],)), scope=HOME)
    assert plan.erase_memory_ids == () and plan.turn_refs == ()


def test_erasure_in_one_scope_leaves_the_other_intact(pair):
    home, exp, _ = pair
    plan = home.plan_erasure(ErasureSelector(actor="tizio"), scope=HOME)
    home.execute_erasure(plan, "a" * 22, scope=HOME)
    assert home.turn("t_same", scope=HOME).raw_text == "[rimosso]"
    assert MARK[EXP] in exp.turn("t_same", scope=EXP).raw_text
    assert MARK[EXP] in exp.get("m_same", scope=EXP).content
    with pytest.raises(Exception):
        exp.execute_erasure(plan, "b" * 22, scope=EXP)               # piano dell'altro scope


def test_file_of_another_scope_does_not_open(pair, tmp_path):
    home, _, _ = pair
    home.close()
    shutil.copy(home.path, tmp_path / "home_experiment_y.db")
    with pytest.raises(ScopeViolation):
        SQLiteMemoryStore.open(tmp_path, Scope("home:experiment_y"))


# ------------------------------------------------------------ attacchi diretti


def test_insert_with_foreign_scope_fails_check(pair):
    home, _, _ = pair
    conn = raw(home)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO memories(id, scope, content, content_hash, modality, durability,"
                     " source, created_at) VALUES ('x','home:experiment_x','c','h','probable',"
                     "'reusable','user',0)")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO turns(turn_ref, scope, role, raw_text, created_at)"
                     " VALUES ('x','personal','user','t',0)")


def test_foreign_key_to_missing_id_fails(pair):
    home, _, _ = pair
    with pytest.raises(sqlite3.IntegrityError):
        raw(home).execute(
            "INSERT INTO evidence(id, memory_id, scope, kind, ref, origin_id, relation,"
            " validated_at) VALUES ('e','m_non_esiste','home','turn','turn:x','turn:x','new',0)")


@pytest.mark.parametrize("sql", [
    "ATTACH DATABASE ':memory:' AS altro",
    "PRAGMA foreign_keys = OFF",
    "PRAGMA secure_delete = OFF",
    "PRAGMA writable_schema = ON",
    "CREATE TABLE intrusa (x)",
    "CREATE TEMP TABLE intrusa (x)",
    "DROP TRIGGER turns_no_delete",
    "CREATE TRIGGER t AFTER INSERT ON memories BEGIN SELECT 1; END",
    "SELECT * FROM sqlite_temp_master",
])
def test_authorizer_denies_dangerous_statements(pair, sql):
    home, _, _ = pair
    with pytest.raises(sqlite3.DatabaseError):
        home._conn.execute(sql)


def test_authorizer_allows_read_pragmas(pair):
    home, _, _ = pair
    assert home._conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    assert home._conn.execute("PRAGMA foreign_keys").fetchone() == (1,)


def test_fts_row_with_foreign_scope_is_not_returned(pair):
    home, _, _ = pair
    conn = raw(home)
    rowid = conn.execute("SELECT rowid FROM memories WHERE id = 'm_same'").fetchone()[0]
    conn.execute("INSERT INTO memories_fts(rowid, content, scope)"
                 " VALUES (?, 'iniettato', 'home:experiment_x')", (rowid,))
    # Con FTS a contenuto esterno, f.scope viene riletto da memories: la difesa vera e'
    # il join su m.scope. La voce manomessa punta a un ricordo di casa, nulla di estraneo.
    for rec in home.search("iniettato", scope=HOME, limit=5):
        assert rec.scope == HOME and MARK[EXP] not in rec.content
    assert home.audit(scope=HOME)                                       # l'audit lo vede
    assert home.check_fts(scope=HOME)["rebuilt"]
    assert home.audit(scope=HOME) == []
    assert home.search("iniettato", scope=HOME, limit=5) == []
