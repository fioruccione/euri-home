"""Cancellazione controllata dei dati personali (§4.5), dal piano alla verifica fisica."""
from __future__ import annotations

import dataclasses
import json
import sqlite3

import pytest

from euri_core.contracts import Evidence
from euri_core.erasure import ErasureSelector
from euri_home.store_sqlite import ErasureRefused, SQLiteMemoryStore, StoreError

from .conftest import EXP, HOME, file_bytes, raw, remember, say

SECRET = "zenzero"
FRAGMENTS = [SECRET, SECRET.upper(), SECRET.capitalize(), "gatto di nome", "fa rumore di notte"]


@pytest.fixture
def scene(home):
    r1 = say(home, "renata", "il mio gatto di nome Zenzero dorme sul termosifone")
    r2 = say(home, "renata", "la caldaia fa rumore di notte, non riesco a dormire")
    s1 = say(home, "saverio", "confermo, la caldaia fa rumore anche in camera mia")
    f1 = say(home, "tizio", "il contatore del gas è in giardino")
    gatto = remember(home, "Renata ha un gatto di nome Zenzero", actor="renata",
                     turn_ref=r1, quote="gatto di nome Zenzero")
    rumore = remember(home, "La caldaia fa rumore di notte", actor="renata", turn_ref=r2,
                      quote="fa rumore di notte")
    home.add_evidence(rumore, Evidence("turn", f"turn:{s1}", quote="la caldaia fa rumore"),
                      scope=HOME)
    assert home.promote(rumore, scope=HOME).promote
    analisi = remember(home, "Il gatto sta vicino al termosifone: casa calda", source="analysis",
                       evidence=(Evidence("memory", f"memory:{gatto}"),))
    contatore = remember(home, "Il contatore del gas è in giardino", actor="tizio", turn_ref=f1,
                         quote="contatore del gas è in giardino")
    return {"turns": (r1, r2, s1, f1), "gatto": gatto, "rumore": rumore, "analisi": analisi,
            "contatore": contatore}


def test_plan_reads_back_and_changes_nothing(home, scene):
    plan = home.plan_erasure(ErasureSelector(actor="renata"), scope=HOME)
    assert plan.summary_it() == "cancello 2 ricordi e 2 frasi; 1 ricordo scende a 'probabile'"
    assert set(plan.erase_memory_ids) == {scene["gatto"], scene["analisi"]}
    assert plan.downgrade_memory_ids == (scene["rumore"],)
    assert home.get(scene["gatto"], scope=HOME).content.endswith("Zenzero")


def test_execute_erases_everywhere(home, scene):
    r1, r2, s1, f1 = scene["turns"]
    plan = home.plan_erasure(ErasureSelector(actor="renata"), scope=HOME)
    report = home.execute_erasure(plan, "autorizzazione-0001", scope=HOME)
    assert report["counts"] == {"turns": 2, "memories_erased": 2, "memories_downgraded": 1,
                                "evidence_deleted": 3}
    # Stato logico
    for t in (r1, r2):
        turn = home.turn(t, scope=HOME)
        assert turn.raw_text == "[rimosso]" and turn.actor is None
    assert home.turn(s1, scope=HOME).raw_text.startswith("confermo")
    for m in ("gatto", "analisi"):
        rec = home.get(scene[m], scope=HOME)
        assert rec.status == "erased" and rec.content == "" and rec.evidence == ()
    rumore = home.get(scene["rumore"], scope=HOME)
    assert rumore.modality == "probable" and rumore.requires_verification
    assert [e.source_id for e in rumore.evidence] == [f"turn:{s1}"]
    assert home.get(scene["contatore"], scope=HOME).status == "active"
    # Verifica (passo 7): FTS, LIKE e byte dei file
    _assert_gone(home)


def _assert_gone(st):
    assert st.search(SECRET, scope=HOME, limit=10) == []
    conn = raw(st)
    for frag in FRAGMENTS[:3] + ["gatto di nome"]:
        like = f"%{frag}%"
        assert conn.execute("SELECT count(*) FROM turns WHERE raw_text LIKE ?", (like,)).fetchone() == (0,)
        assert conn.execute("SELECT count(*) FROM memories WHERE content LIKE ?", (like,)).fetchone() == (0,)
        assert conn.execute("SELECT count(*) FROM evidence WHERE quote LIKE ?", (like,)).fetchone() == (0,)
    conn.close()
    files = file_bytes(st)
    assert {st.path.name, st.journal_path.name} <= set(files)
    for name, data in files.items():
        for frag in [SECRET, SECRET.upper(), SECRET.capitalize(), "gatto di nome"]:
            assert frag.encode("utf-8") not in data, f"{frag!r} trovato in {name}"


def test_journal_holds_only_ids_counts_and_hash(home, scene):
    plan = home.plan_erasure(ErasureSelector(actor="renata"), scope=HOME)
    home.execute_erasure(plan, "autorizzazione-0002", scope=HOME)
    lines = home.journal_path.read_text().splitlines()
    entry = json.loads(lines[0])
    assert set(entry) == {"scope", "plan_hash", "authorization_id", "executed_at", "turn_refs",
                          "erased_memory_ids", "downgraded_memory_ids", "counts"}
    assert SECRET not in lines[0].lower() and "renata" not in lines[0]
    assert oct(home.journal_path.stat().st_mode & 0o777) == "0o600"


def test_refusals(home, scene, exp):
    sel = ErasureSelector(actor="renata")
    plan = home.plan_erasure(sel, scope=HOME)
    tampered = dataclasses.replace(plan, erase_memory_ids=(scene["contatore"],))
    with pytest.raises(ErasureRefused):
        home.execute_erasure(tampered, "autorizzazione-0003", scope=HOME)     # hash non torna
    with pytest.raises(ErasureRefused):
        home.execute_erasure(plan, "corta", scope=HOME)
    foreign = exp.plan_erasure(ErasureSelector(text="niente"), scope=EXP)
    with pytest.raises(ErasureRefused):
        home.execute_erasure(foreign, "autorizzazione-0004", scope=HOME)
    say(home, "renata", "ah, e il gatto mangia crocchette")                  # dati cambiati
    with pytest.raises(ErasureRefused):
        home.execute_erasure(plan, "autorizzazione-0005", scope=HOME)
    plan = home.plan_erasure(sel, scope=HOME)
    home.execute_erasure(plan, "autorizzazione-0006", scope=HOME)
    with pytest.raises(ErasureRefused):
        home.execute_erasure(plan, "autorizzazione-0007", scope=HOME)         # gia' eseguito
    other = home.plan_erasure(ErasureSelector(text="contatore"), scope=HOME)
    with pytest.raises(ErasureRefused):
        home.execute_erasure(other, "autorizzazione-0006", scope=HOME)        # monouso
    with pytest.raises(ValueError):
        home.plan_erasure(ErasureSelector(), scope=HOME)                      # selettore vuoto


def test_by_text_and_by_memory_id(home, scene):
    plan = home.plan_erasure(ErasureSelector(memory_ids=(scene["contatore"],)), scope=HOME)
    assert plan.erase_memory_ids == (scene["contatore"],) and plan.turn_refs == ()
    plan = home.plan_erasure(ErasureSelector(text="ZENZERO"), scope=HOME)
    assert scene["gatto"] in plan.erase_memory_ids and scene["analisi"] in plan.erase_memory_ids
    assert plan.turn_refs == (scene["turns"][0],)
    home.execute_erasure(plan, "autorizzazione-0008", scope=HOME)
    assert home.search("zenzero", scope=HOME, limit=5) == []


def test_erased_memory_cannot_come_back(home, scene):
    plan = home.plan_erasure(ErasureSelector(memory_ids=(scene["gatto"],)), scope=HOME)
    home.execute_erasure(plan, "autorizzazione-0009", scope=HOME)
    conn = raw(home)
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("UPDATE memories SET content = 'torno', status = 'active' WHERE id = ?",
                     (scene["gatto"],))
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM erasure_log")


def test_restore_from_backup_reapplies_erasures(home, scene, tmp_path, clock):
    backups = tmp_path / "backup"
    old = home.backup(backups)
    assert SECRET.capitalize().encode() in old.read_bytes()           # il backup e' di prima
    plan = home.plan_erasure(ErasureSelector(actor="renata"), scope=HOME)
    home.execute_erasure(plan, "autorizzazione-0010", scope=HOME)
    home.close()
    restored = SQLiteMemoryStore.restore(old, tmp_path, HOME, clock=clock)
    try:
        assert restored.get(scene["gatto"], scope=HOME).status == "erased"
        assert restored.turn(scene["turns"][0], scope=HOME).raw_text == "[rimosso]"
        assert raw(restored).execute("SELECT reapplied FROM erasure_log").fetchall() == [(1,)]
        _assert_gone(restored)
    finally:
        restored.close()


def test_backup_rotation_keeps_seven_days(home, tmp_path, clock):
    dest = tmp_path / "backup"
    first = home.backup(dest)
    clock.t += 3 * 86400
    second = home.backup(dest)
    clock.t += 5 * 86400
    third = home.backup(dest)
    names = sorted(p.name for p in dest.iterdir())
    assert first.name not in names and {second.name, third.name} <= set(names)
    # un file solo per copia: niente -wal/-shm accanto, nemmeno dopo una lettura
    import sqlite3
    c = sqlite3.connect(f"file:{third}?mode=ro", uri=True)
    assert c.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    c.close()
    assert sorted(p.name for p in dest.iterdir()) == sorted([second.name, third.name])


def test_restore_refuses_backup_of_other_scope(exp, tmp_path):
    b = exp.backup(tmp_path / "b")
    with pytest.raises(Exception):
        SQLiteMemoryStore.restore(b, tmp_path, HOME)


def test_corrupted_journal_blocks_opening(home, scene, clock):
    plan = home.plan_erasure(ErasureSelector(memory_ids=(scene["gatto"],)), scope=HOME)
    home.execute_erasure(plan, "autorizzazione-0011", scope=HOME)
    home.close()
    good = home.journal_path.read_text()
    home.journal_path.write_text(good + "{rotto\n")
    with pytest.raises(StoreError):
        SQLiteMemoryStore.open(home.path.parent, HOME, clock=clock)
    home.journal_path.write_text(good)
