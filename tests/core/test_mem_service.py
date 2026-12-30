"""Servizio della memoria: scambio intero e messaggi di ricordi rifiutati fuori dalla conversazione."""
import importlib
import time

import pytest

from euri_core.scope import home_scope
from euri_home.store_sqlite import SQLiteMemoryStore

H = home_scope()


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("EURI_M3", "1")
    m = importlib.reload(importlib.import_module("euri_home.mem_service"))
    m.STORE = SQLiteMemoryStore.open(tmp_path, H, create=True); m.RICORDI = m.Ricordi(m.STORE, H, famiglia=(), chiedi=lambda x: [])
    yield m
    m.STORE.close()


def _t(n, u, a, t):
    return [{"role": "user", "text": u, "turn_ref": f"s:{n}:u", "quando": t}, {"role": "assistant", "text": a, "turn_ref": f"s:{n}:a", "quando": t + 1}]


def test_scambio_intero_o_niente(mem, monkeypatch):
    ora = time.time(); mem._append_scambio("silvio", "s", _t(0, "ciao", "Ciao!", ora - 50)); mem._append_scambio("silvio", "s", _t(0, "ciao", "Ciao!", ora - 50))
    assert [t["text"] for t in mem._capsule("silvio")["turni"]] == ["ciao", "Ciao!"]
    vero, n = mem.STORE.append_turn, []

    def rotto(t, **k):
        n.append(1)
        if len(n) == 2:
            raise RuntimeError
        return vero(t, **k)
    monkeypatch.setattr(mem.STORE, "append_turn", rotto)
    with pytest.raises(RuntimeError):
        mem._append_scambio("silvio", "s", _t(1, "e domani?", "Domani piove.", ora - 40))
    monkeypatch.undo()
    assert len(mem._capsule("silvio")["turni"]) == 2


def test_rifiutato_fuori_dalla_ripresa(mem):
    from euri_core.contracts import Evidence, MemoryRecord, Provenance
    ora = time.time()
    mem._append_scambio("silvio", "s", _t(0, "la caldaia sta in cantina", "Ok, in cantina.", ora - 50))
    mem._append_scambio("silvio", "s", _t(1, "ho fame", "Mangia!", ora - 40))
    mid = mem.STORE.save(MemoryRecord("", H, "La caldaia sta in cantina", Provenance("conversation", "silvio", "s:0:u"), "probable", "reusable",
                         requires_verification=True, evidence=(Evidence("turn", "turn:s:0:u", "silvio", "la caldaia sta in cantina"),)), scope=H)
    mem.RICORDI.rifiuta("silvio", mid)
    assert [t["text"] for t in mem._capsule("silvio")["turni"]] == ["ho fame", "Mangia!"]


def test_rifiutato_fuori_anche_dalle_parole_di_euri(mem):
    from euri_core.contracts import Evidence, MemoryRecord, Provenance
    ora = time.time(); chiesta = "cosa mi avevi risposto sulla caldaia?"
    mem._append_scambio("silvio", "s", _t(0, "la caldaia sta in cantina", "Va bene, la caldaia si trova in cantina.", ora - 90000))
    mid = mem.STORE.save(MemoryRecord("", H, "La caldaia sta in cantina", Provenance("conversation", "silvio", "s:0:u"), "probable", "reusable",
                         requires_verification=True, evidence=(Evidence("turn", "turn:s:0:u", "silvio", "la caldaia sta in cantina"),)), scope=H)
    assert "s:0:a" in {v["turn_ref"] for v in mem._recall("silvio", chiesta)["verbatim"]}
    mem.RICORDI.rifiuta("silvio", mid)
    assert mem._recall("silvio", chiesta)["verbatim"] == []
