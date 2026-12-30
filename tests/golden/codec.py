"""Codifica tipizzata dei casi golden (stessa codifica di F0/tools/trace_run.py).

Le classi registrate in F0 hanno i nomi di Euri (``core.intent_router.Intent``);
``CLASS_MAP`` le traduce nelle classi di Euri Core per decodificare gli input, e
``REVERSE`` riporta i nomi di Euri Core a quelli di Euri per confrontare gli output.
Licenza: Apache-2.0.
"""
from __future__ import annotations

import dataclasses
import datetime as _dt
import enum
import importlib
import json

CLASS_MAP = {
    "core.intent_router.Intent": "euri_core.lang_it.intent_router.Intent",
    "core.action_controller.ActionEffect": "euri_core.action_policy.ActionEffect",
    "core.action_controller.ActionAuthority": "euri_core.action_policy.ActionAuthority",
    "core.action_controller.ActionDisposition": "euri_core.action_policy.ActionDisposition",
    "core.action_controller.ActionCapability": "euri_core.action_policy.ActionCapability",
    "core.action_controller.ActionProposal": "euri_core.action_policy.ActionProposal",
    "core.action_controller.ActionDecision": "euri_core.action_policy.ActionDecision",
    "core.memory_scope.ScopeCommand": "euri_core.scope.ScopeCommand",
}
REVERSE = {v: k for k, v in CLASS_MAP.items()}


class NotReplayable(Exception):
    pass


def _cls(qualified: str):
    target = CLASS_MAP.get(qualified)
    if target is None:
        raise NotReplayable(f"classe senza corrispondente in Euri Core: {qualified}")
    module, _, name = target.rpartition(".")
    return getattr(importlib.import_module(module), name)


def _name(obj_type) -> str:
    full = f"{obj_type.__module__}.{obj_type.__qualname__}"
    return REVERSE.get(full, full)


def enc(value, depth=0):
    if depth > 40:
        raise ValueError("depth")
    if isinstance(value, enum.Enum):
        return {"__enum__": _name(type(value)), "value": enc(value.value, depth + 1)}
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return {"__float__": repr(value)}
        return value
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            "__dataclass__": _name(type(value)),
            "fields": {f.name: enc(getattr(value, f.name), depth + 1)
                       for f in dataclasses.fields(value)},
        }
    if isinstance(value, _dt.datetime):
        return {"__datetime__": value.isoformat()}
    if isinstance(value, _dt.date):
        return {"__date__": value.isoformat()}
    if isinstance(value, tuple):
        return {"__tuple__": [enc(v, depth + 1) for v in value]}
    if isinstance(value, list):
        return [enc(v, depth + 1) for v in value]
    if isinstance(value, (set, frozenset)):
        items = [enc(v, depth + 1) for v in value]
        return {"__set__": sorted(items, key=lambda x: json.dumps(x, sort_keys=True))}
    if isinstance(value, dict):
        return {k: enc(v, depth + 1) for k, v in value.items()}
    if isinstance(value, bytes):
        return {"__bytes__": value.hex()}
    raise ValueError(type(value).__name__)


def dec(v):
    if isinstance(v, list):
        return [dec(x) for x in v]
    if not isinstance(v, dict):
        return v
    if "__tuple__" in v:
        return tuple(dec(x) for x in v["__tuple__"])
    if "__set__" in v:
        return set(_hashable(dec(x)) for x in v["__set__"])
    if "__datetime__" in v:
        return _dt.datetime.fromisoformat(v["__datetime__"])
    if "__date__" in v:
        return _dt.date.fromisoformat(v["__date__"])
    if "__float__" in v:
        return float(v["__float__"])
    if "__bytes__" in v:
        return bytes.fromhex(v["__bytes__"])
    if "__enum__" in v:
        return _cls(v["__enum__"])(dec(v["value"]))
    if "__dataclass__" in v:
        return _cls(v["__dataclass__"])(**{k: dec(x) for k, x in v["fields"].items()})
    return {k: dec(x) for k, x in v.items()}


def _hashable(x):
    if isinstance(x, list):
        return tuple(_hashable(i) for i in x)
    if isinstance(x, dict):
        raise NotReplayable("dict in set")
    return x
