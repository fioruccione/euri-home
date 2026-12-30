"""Probe delle capacita' (F4, §11): ogni difetto del server spegne le funzioni giuste."""
from __future__ import annotations

import json

import pytest

from euri_core.ports import FrozenClock
from euri_core.scope import Scope
from euri_home.llm_openai import LLMConfig, OpenAILLM
from euri_home.llm_probe import FEATURES, Prober, load_report, save_report
from euri_home.store_sqlite import SQLiteMemoryStore

from ..fakellama import Behaviour, FakeLlama

KEY = "chiave-di-prova-123"
HOME = Scope("home")


def probe(behaviour: Behaviour | None = None, url: str | None = None, key=KEY):
    if url:
        llm = OpenAILLM(LLMConfig(base_url=url, api_key_file=None), api_key=key)
        return Prober(llm, clock=FrozenClock(1000.0), cancel_wait_s=2).run()
    with FakeLlama(behaviour) as f:
        llm = OpenAILLM(LLMConfig(base_url=f.url, api_key_file=None), api_key=key)
        return Prober(llm, clock=FrozenClock(1000.0), cancel_wait_s=2).run()


def by_name(rep):
    return {c.name: c for c in rep.checks}


def test_healthy_server_enables_everything():
    rep = probe()
    c = by_name(rep)
    assert all(c[n].ok for n in c), {n: c[n].detail for n in c if not c[n].ok}
    assert rep.features() == {f: [] for f in FEATURES}
    assert rep.server == {"build_info": "b9999-finto", "total_slots": 2}
    assert rep.strategy()["generazione_si_ferma_alla_chiusura"] is True
    assert rep.strategy()["dream_max_tokens_per_chiamata"] == 256


@pytest.mark.parametrize("behaviour,failing,disabled", [
    (Behaviour(honor_max_tokens=False), {"max_tokens"}, set(FEATURES)),
    (Behaviour(grammar="broken"), {"json_schema"}, {"estrazione_strutturata", "dream"}),
    (Behaviour(slots=1), {"slots", "parallel_realtime"}, {"dream"}),
    (Behaviour(stop_on_disconnect=False), {"cancel_on_disconnect"}, set()),
    (Behaviour(cache=False), {"prompt_cache"}, set()),
    (Behaviour(nondeterministic=True), {"deterministic_without_cache"}, set()),
    (Behaviour(key=None), {"api_key_enforced"}, set()),
])
def test_each_defect_turns_off_the_right_features(behaviour, failing, disabled):
    rep = probe(behaviour)
    c = by_name(rep)
    assert {n for n in c if not c[n].ok} == failing, {n: c[n].detail for n in c}
    assert {f for f, miss in rep.features().items() if miss} == disabled
    for n in failing:
        assert c[n].informative == (not disabled)


def test_not_stopping_keeps_the_256_token_limit():
    rep = probe(Behaviour(stop_on_disconnect=False, token_delay=0.002))
    s = rep.strategy()
    assert s["generazione_si_ferma_alla_chiusura"] is False
    assert s["dream_max_tokens_per_chiamata"] == 256


def test_server_down_stops_after_health():
    rep = probe(url="http://127.0.0.1:9")
    assert [c.name for c in rep.checks] == ["health"] and not rep.checks[0].ok
    assert all(rep.features().values())


def test_report_is_saved_in_meta_and_other_keys_are_refused(tmp_path):
    rep = probe()
    st = SQLiteMemoryStore.open(tmp_path, HOME, create=True, clock=FrozenClock(1000.0))
    try:
        save_report(st, rep, scope=HOME)
        back = load_report(st, scope=HOME)
        assert back["version"] == rep.version and back["features"]["dream"] == []
        assert json.loads(rep.to_json()) == back
        for k in ("schema_version", "instance_scope", "cleanup_pending"):
            with pytest.raises(ValueError):
                st.set_meta(k, "x", scope=HOME)
        assert st.audit(scope=HOME) == []
    finally:
        st.close()
