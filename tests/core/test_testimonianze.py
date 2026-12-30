"""Una domanda su cio' che ci si e' detti, e la risposta di Euri, non diventano la prova che se ne sia parlato."""
import time

import pytest

import euri_home.mem_service as m
from euri_core.contracts import Turn
from euri_core.scope import home_scope
from euri_home.store_sqlite import SQLiteMemoryStore

H = home_scope()


@pytest.fixture
def mem(tmp_path, monkeypatch):
    s = SQLiteMemoryStore.open(tmp_path, H, create=True)
    s._ensure_turns_fts()
    monkeypatch.setattr(m, "STORE", s); monkeypatch.setattr(m, "M3_ON", False)
    yield s
    s.close()


def scambio(n, utente, euri, sess="s", eta=86400 * 3):
    t = time.time() - eta + n
    m._append_scambio("flora", sess, [{"role": "user", "text": utente, "turn_ref": "%s:%d:u" % (sess, n), "quando": t},
                                      {"role": "assistant", "text": euri, "turn_ref": "%s:%d:a" % (sess, n), "quando": t + .1}])


def trovati(q):
    return [v["testo"] for v in m._recall("flora", q)["verbatim"]]


def test_la_conferma_sbagliata_non_si_ritrova(mem):
    scambio(0, "come ti ho già spiegato, la lavastoviglie riparte sotto i 2400 watt, no?", "Sì, la lavastoviglie: me l'avevi spiegato tu.")
    for q in ("te l'ho spiegato io come riparte la lavastoviglie, vero?", "cosa mi avevi detto della lavastoviglie?", "la lavastoviglie riparte?"):
        assert trovati(q) == [], q
    assert mem.turn("s:0:u", scope=H).raw_text.startswith("come ti ho già")      # l'archivio resta intero


def test_il_racconto_vero_resta(mem):
    vero = "sai, la lavastoviglie l'ho programmata io a novembre"
    scambio(0, vero, "Bella idea, la lavastoviglie!"); scambio(1, "te l'ho detto io della lavastoviglie, vero?", "Sì, la lavastoviglie, a novembre.")
    assert trovati("te l'ho detto io della lavastoviglie, vero?") == [vero]
    assert trovati("cosa mi avevi detto della lavastoviglie?") == ["Bella idea, la lavastoviglie!", vero]


def test_la_ripresa_conserva_il_segno(mem):
    scambio(0, "domani la lavastoviglie la carico io", "Va bene.", eta=600); scambio(1, "te l'ho detto io, vero?", "Sì.", eta=600)
    assert [t["testimone"] for t in m._capsule("flora")["turni"]] == [True, True, False, False]
