"""Comportamento dell'Action Controller (metodi di classe non coperti dai golden).

I primi quattro test sono portati da Euri ``tests/test_action_controller.py``
(commit f59ad17, Apache-2.0) togliendo daemon, Redis e Ollama. Gli altri
verificano ``propose()`` con un modello finto attraverso la porta LLMClient.
"""
from __future__ import annotations

import json

from euri_core.action_policy import (
    ActionAuthority, ActionCapability, ActionController, ActionDisposition,
    ActionEffect, ActionProposal, has_explicit_agenda_authority, looks_actionable,
)
from euri_core.ports import FrozenClock, LLMResponse, LLMUnavailable


class FakeLLM:
    def __init__(self, payload, *, raw: str | None = None, fail: bool = False):
        self.payload, self.raw, self.fail = payload, raw, fail
        self.calls = []

    def complete(self, messages, *, max_tokens, temperature=0.0, json_schema=None, timeout_s=30.0):
        self.calls.append({"messages": messages, "max_tokens": max_tokens, "temperature": temperature})
        if self.fail:
            raise LLMUnavailable("spento")
        return LLMResponse(self.raw if self.raw is not None else json.dumps(self.payload, ensure_ascii=False))


TODO = "todo-1"
AGENDA = [
    ActionCapability("agenda.complete", "chiude", ActionEffect.REVERSIBLE,
                     target_required=True, allowed_target_ids=frozenset({TODO})),
    ActionCapability("agenda.reschedule", "sposta", ActionEffect.REVERSIBLE,
                     target_required=True, allowed_target_ids=frozenset({TODO})),
]
TARGETS = {TODO: {"id": TODO, "content": "Controllare la caldaia del secondo piano"}}


# ------------------------------------------------------------ portati da Euri

def test_policy_boundaries():
    reversible = AGENDA[0]
    external = ActionCapability("send.mail", "invia", ActionEffect.EXTERNAL)
    readonly = ActionCapability("gpu.read", "legge", ActionEffect.READ_ONLY)
    c = ActionController(FakeLLM({}))
    explicit = ActionProposal("agenda.complete", {}, TODO, ActionAuthority.USER_EXPLICIT, 0.99)
    assert c.decide(explicit, [reversible]).disposition == ActionDisposition.EXECUTE
    missing = ActionProposal("agenda.complete", {}, None, ActionAuthority.USER_EXPLICIT, 0.99)
    assert c.decide(missing, [reversible]).disposition == ActionDisposition.CLARIFY
    send = ActionProposal("send.mail", {}, None, ActionAuthority.USER_EXPLICIT, 0.99)
    assert c.decide(send, [external]).disposition == ActionDisposition.CONFIRM
    self_read = ActionProposal("gpu.read", {}, None, ActionAuthority.EURI_PROPOSED, 0.99)
    assert c.decide(self_read, [readonly]).disposition == ActionDisposition.CONFIRM
    assert c.decide(self_read, [readonly], allow_euri_read_only=True).disposition == ActionDisposition.EXECUTE


def test_controller_can_return_an_explicit_conversation_decision():
    c = ActionController(FakeLLM({}))
    conv = ActionProposal("", {}, None, ActionAuthority.NONE, 0.99, request_kind="conversation")
    assert c.decide(conv, []).disposition == ActionDisposition.CONVERSE


def test_action_hint_is_recall_only():
    assert looks_actionable("Considero chiuso, lo rifacciamo più avanti")
    assert looks_actionable("Puoi controllarla adesso?")
    assert not looks_actionable("Euri, ho dei todo in sospeso?")
    assert not looks_actionable("È interessante quello che dici sui polimeri")


def test_explicit_agenda_authority_forms():
    assert has_explicit_agenda_authority("Puoi rimandarlo a domani?", "agenda.reschedule")
    assert has_explicit_agenda_authority("Vorrei sospendere il checkpoint hardware.", "agenda.suspend")
    assert has_explicit_agenda_authority("Puoi chiudere il todo Pegaso?", "agenda.complete")
    assert has_explicit_agenda_authority("Quello per me non è più da fare.", "agenda.complete")
    assert not has_explicit_agenda_authority("domani avrò i risultati", "agenda.reschedule")


# ------------------------------------------------------- decide: casi limite

def test_decide_fails_closed():
    c = ActionController(FakeLLM({}))
    assert c.decide(None, AGENDA).disposition == ActionDisposition.ABSTAIN
    low = ActionProposal("agenda.complete", {}, TODO, ActionAuthority.USER_EXPLICIT, 0.81)
    assert c.decide(low, AGENDA).reason == "unknown_or_low_confidence"
    unknown = ActionProposal("caldaia.spegni", {}, None, ActionAuthority.USER_EXPLICIT, 0.99)
    assert c.decide(unknown, AGENDA).disposition == ActionDisposition.ABSTAIN
    none = ActionProposal("agenda.complete", {}, TODO, ActionAuthority.NONE, 0.99)
    assert c.decide(none, AGENDA).reason == "no_current_authority"
    foreign = ActionProposal("agenda.complete", {}, "todo-x", ActionAuthority.USER_EXPLICIT, 0.99)
    assert c.decide(foreign, AGENDA).reason == "invalid_target"
    destructive = ActionCapability("db.drop", "cancella", ActionEffect.DESTRUCTIVE)
    drop = ActionProposal("db.drop", {}, None, ActionAuthority.USER_EXPLICIT, 0.99)
    assert c.decide(drop, [destructive]).disposition == ActionDisposition.CONFIRM


# ------------------------------------------------------- propose con modello finto

def _proposal(payload, text, *, origin="user", raw=None):
    llm = FakeLLM(payload, raw=raw)
    c = ActionController(llm, clock=FrozenClock(1_797_000_000.0))
    p = c.propose(text, previous_euri_turn="", capabilities=AGENDA,
                  origin=origin, targets_by_id=TARGETS)
    return p, llm


def test_propose_uses_port_with_deterministic_settings():
    p, llm = _proposal({"capability": "agenda.complete", "target_id": TODO,
                        "authority": "user_explicit", "confidence": 0.95},
                       "Puoi chiudere il controllo della caldaia?")
    assert llm.calls[0]["temperature"] == 0.0 and llm.calls[0]["max_tokens"] == 500
    assert p.authority == ActionAuthority.USER_EXPLICIT and p.target_id == TODO
    assert p.trace_id == "action:f0000000-0000-4000-8000-000000000001"


def test_narrative_future_loses_authority():
    p, _ = _proposal({"capability": "agenda.reschedule", "target_id": TODO,
                      "authority": "user_explicit", "confidence": 0.99},
                     "Domani controllo la caldaia del secondo piano.")
    assert p.authority == ActionAuthority.NONE
    assert "gesto agenda non esplicito" in p.reason


def test_ungrounded_target_is_dropped():
    p, _ = _proposal({"capability": "agenda.complete", "target_id": TODO,
                      "authority": "user_explicit", "confidence": 0.99},
                     "Puoi chiudere quello delle tende?")
    assert p.target_id is None and "non grounded" in p.reason


def test_alternative_and_self_origin_are_euri_proposed():
    p, _ = _proposal({"capability": "agenda.complete", "target_id": TODO, "mode": "alternative",
                      "authority": "user_explicit", "confidence": 0.99},
                     "Puoi chiudere la caldaia?")
    assert p.alternative and p.authority == ActionAuthority.EURI_PROPOSED and p.integrate_response
    p, _ = _proposal({"capability": "agenda.complete", "target_id": TODO,
                      "authority": "user_explicit", "confidence": 0.99},
                     "Chiudo il controllo caldaia", origin="euri")
    assert p.authority == ActionAuthority.EURI_PROPOSED


def test_bad_model_output_gives_no_proposal():
    p, _ = _proposal(None, "Puoi chiudere la caldaia?", raw="non è JSON")
    assert p is None
    p, _ = _proposal(None, "Puoi chiudere la caldaia?", raw="<think>x</think>[1,2]")
    assert p is None


def test_model_values_are_clamped_and_sanitised():
    p, _ = _proposal({"capability": "null", "authority": "sudo", "confidence": 7,
                      "request_kind": "boh", "args": "rm -rf"}, "Puoi chiudere?")
    assert p.capability == "" and p.authority == ActionAuthority.NONE
    assert p.confidence == 1.0 and p.request_kind == "operation" and p.args == {}


def test_missing_or_failing_model_means_no_proposal():
    c = ActionController(None)
    assert c.propose("Puoi chiudere?", previous_euri_turn="", capabilities=AGENDA) is None
    c = ActionController(FakeLLM({}, fail=True))
    assert c.propose("Puoi chiudere?", previous_euri_turn="", capabilities=AGENDA) is None
