"""Client verso llama-server (F4, §9): contro un server HTTP vero ma finto."""
from __future__ import annotations

import os
import socket

import pytest

from euri_core.ports import LLMClient, LLMMessage, LLMUnavailable
from euri_home.llm_openai import (LLMAuthError, LLMConfig, LLMInvalidOutput, OpenAILLM,
                                  busy_slots, parse_metrics, read_secret)

from ..fakellama import Behaviour, FakeLlama

KEY = "chiave-di-prova-123"
SCHEMA = {"type": "object", "required": ["stanza", "gradi"],
          "properties": {"stanza": {"type": "string"}, "gradi": {"type": "integer"}}}
U = lambda t: [LLMMessage("system", "Sei la casa."), LLMMessage("user", t)]  # noqa: E731


def client(fake, **cfg):
    return OpenAILLM(LLMConfig(base_url=fake.url, api_key_file=None, **cfg), api_key=KEY)


def test_basic_request_shape_and_port():
    with FakeLlama() as f:
        llm = client(f, chat_template_kwargs={"enable_thinking": False})
        assert isinstance(llm, LLMClient)
        r = llm.complete(U("Rispondi solo con la parola: pronto"), max_tokens=16)
        assert r.text.startswith("pronto") and r.reasoning == "penso alla risposta"
        body = f.requests[-1]
        assert body["max_tokens"] == 16 and body["temperature"] == 0.0
        assert body["cache_prompt"] is True and body["stream"] is False
        assert body["chat_template_kwargs"] == {"enable_thinking": False}
        assert "response_format" not in body


def test_json_schema_is_sent_and_validated():
    with FakeLlama() as f:
        r = client(f).complete(U("json"), max_tokens=64, json_schema=SCHEMA)
        assert r.text == '{"stanza": "cucina", "gradi": 21}'
        assert f.requests[-1]["response_format"]["json_schema"]["schema"] == SCHEMA


def test_invalid_json_retries_once_then_fails():
    with FakeLlama(Behaviour(grammar="broken_once")) as f:
        llm = client(f)
        assert llm.complete(U("json"), max_tokens=64, json_schema=SCHEMA).text.endswith("21}")
        assert len(f.requests) == 2 and llm.stats["invalid_json"] == 1
    with FakeLlama(Behaviour(grammar="broken")) as f:
        with pytest.raises(LLMInvalidOutput):
            client(f).complete(U("json"), max_tokens=64, json_schema=SCHEMA)
        assert len(f.requests) == 2                   # un solo nuovo tentativo


def test_reasoning_in_think_tags_is_removed():
    with FakeLlama(Behaviour(reasoning="think_tag")) as f:
        r = client(f).complete(U("Quanto fa 2+3?"), max_tokens=16)
        assert r.text == "5" and r.reasoning == "penso alla risposta"
    content, reasoning = OpenAILLM._split_reasoning("risposta <think>troncato a met", "")
    assert content == "risposta" and reasoning == "troncato a met"


def test_over_max_tokens_is_flagged():
    with FakeLlama(Behaviour(honor_max_tokens=False)) as f:
        llm = client(f)
        r = llm.complete(U("Elenca cento nomi di città"), max_tokens=12)
        assert r.usage.get("over_max_tokens") is True and llm.stats["over_max_tokens"] == 1


def test_errors_become_llm_unavailable():
    with FakeLlama() as f:
        with pytest.raises(LLMAuthError):
            OpenAILLM(LLMConfig(base_url=f.url, api_key_file=None), api_key="sbagliata"
                      ).complete(U("x"), max_tokens=4)
    with FakeLlama(Behaviour(status_override=503)) as f:
        with pytest.raises(LLMUnavailable, match="HTTP 503"):
            client(f).complete(U("x"), max_tokens=4)
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    with pytest.raises(LLMUnavailable):
        OpenAILLM(LLMConfig(base_url=f"http://127.0.0.1:{port}", api_key_file=None),
                  api_key=KEY).complete(U("x"), max_tokens=4)


def test_timeout_becomes_unavailable():
    with FakeLlama(Behaviour(token_delay=0.5)) as f:
        with pytest.raises(LLMUnavailable):
            client(f).complete(U("Elenca cento nomi di città"), max_tokens=50, timeout_s=0.3)


def test_only_chat_post_and_listed_gets():
    with FakeLlama() as f:
        llm = client(f)
        for method, path in (("POST", "/slots/0?action=erase"), ("POST", "/completion"),
                             ("GET", "/api/services"), ("DELETE", "/v1/chat/completions")):
            with pytest.raises(ValueError):
                llm._open(method, path, {}, 5)
        assert f.requests == []
    with pytest.raises(ValueError):
        OpenAILLM(LLMConfig(base_url="http://h:1/v1", api_key_file=None), api_key=KEY)


def test_key_file_permissions_and_no_leaks(tmp_path):
    p = tmp_path / "k"
    p.write_text(KEY + "\n")
    os.chmod(p, 0o644)
    with pytest.raises(LLMAuthError, match="600"):
        read_secret(p)
    os.chmod(p, 0o600)
    assert read_secret(p) == KEY
    with FakeLlama() as f:
        llm = OpenAILLM(LLMConfig(base_url=f.url, api_key_file=str(p)))
        assert KEY not in repr(llm) and KEY not in repr(llm.cfg) and str(p) not in repr(llm.cfg)
        f.b.status_override = 500
        with pytest.raises(LLMUnavailable) as e:
            llm.complete(U("x"), max_tokens=4)
        assert KEY not in str(e.value)


def test_stream_can_be_interrupted_and_frees_the_slot():
    with FakeLlama() as f:
        llm = client(f)
        seen = []
        r = llm.stream(U("Scrivi un racconto"), max_tokens=2000, on_token=seen.append,
                       should_stop=lambda n: n >= 64)
        assert r.finish_reason == "interrotto" and r.tokens == 64 and len(seen) == 64
        from euri_home.llm_openai import wait_idle
        assert wait_idle(llm, timeout_s=3) is not None
        full = llm.stream(U("Scrivi un racconto"), max_tokens=40)
        assert full.finish_reason == "length" and full.tokens == 40


def test_metrics_and_slots_helpers():
    m = parse_metrics('# HELP x\nllamacpp:tokens_predicted_total{a="b"} 42\nfoo 1.5\nbad line x\n')
    assert m == {"llamacpp:tokens_predicted_total": 42.0, "foo": 1.5}
    assert busy_slots([{"id": 0, "is_processing": True}, {"id": 1, "is_processing": False}]) == [0]
    assert busy_slots("non una lista") == []
