"""FTS5 di recall (M2) a livello store: isolamento, validità temporale, e la proprietà
critica che un turno CANCELLATO (erasure) non è più recuperabile dal canale verbatim.
"""
from __future__ import annotations

import pytest

from euri_core.contracts import MemoryRecord, Provenance, Turn
from euri_core.erasure import ErasureSelector
from euri_core.ports import FrozenClock
from euri_core.scope import Scope
from euri_home.store_sqlite import SQLiteMemoryStore

HOME = Scope("home")
T0 = 1_765_000_000.0


@pytest.fixture
def store(tmp_path):
    st = SQLiteMemoryStore.open(tmp_path, HOME, create=True, clock=FrozenClock(T0, step=1.0))
    yield st
    st.close()


def test_search_turns_isolamento_e_tempo(store):
    store.append_turn(Turn("u_f", HOME, "user", "flora", "Il mio ombrello è giallo.",
                           T0 + 1, conversation_id="s1"), scope=HOME)
    store.append_turn(Turn("u_s", HOME, "user", "saverio", "Il mio ombrello è blu.",
                           T0 + 2, conversation_id="s2"), scope=HOME)
    flora = store.search_turns("ombrello", scope=HOME, actor="flora", now=T0 + 10)
    assert [t.ref for t in flora] == ["u_f"]                 # non vede quello di saverio
    # finestra temporale
    assert store.search_turns("ombrello", scope=HOME, actor="flora",
                              within_s=0.5, now=T0 + 100) == []


def test_turno_cancellato_non_recuperabile(store):
    store.append_turn(Turn("u_seg", HOME, "user", "flora",
                           "La parola segreta è zenzero.", T0 + 1, conversation_id="s1"),
                      scope=HOME)
    assert store.search_turns("zenzero", scope=HOME, actor="flora", now=T0 + 10)
    # erasure dei turni di flora
    plan = store.plan_erasure(ErasureSelector(actor="flora"), scope=HOME)
    store.execute_erasure(plan, "autorizzazione-fts-0001", scope=HOME)
    # dopo la cancellazione il contenuto NON è più ricercabile
    assert store.search_turns("zenzero", scope=HOME, actor="flora", now=T0 + 10) == []
    assert store.search_turns("zenzero", scope=HOME, now=T0 + 10) == []


def test_recall_memories_esclude_passive_e_scaduti(store):
    store.save(MemoryRecord("m_ok", HOME, "La password del wifi è tramonto.",
                            Provenance("user", None), modality="asserted", durability="reusable",
                            knowledge_class="observation", created_at=T0 + 1), scope=HOME)
    store.save(MemoryRecord("m_pass", HOME, "Nota passiva: forse tramonto piace.",
                            Provenance("passive", "flora"), modality="probable",
                            created_at=T0 + 1), scope=HOME)
    store.save(MemoryRecord("m_exp", HOME, "Promemoria tramonto scaduto.",
                            Provenance("user", None), modality="asserted", created_at=T0 + 1,
                            expires_at=T0 + 5), scope=HOME)
    got = {m.id for m in store.recall_memories("tramonto", scope=HOME, actor="flora", now=T0 + 10)}
    assert got == {"m_ok"}                                  # passive escluso, scaduto escluso
    # con include_passive la base può includerlo (per usi futuri), ma di default NO
    got2 = {m.id for m in store.recall_memories("tramonto", scope=HOME, actor="flora",
                                                now=T0 + 10, include_passive=True)}
    assert "m_pass" in got2
