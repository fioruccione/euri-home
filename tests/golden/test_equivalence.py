"""Equivalenza tra Euri (casi golden registrati in F0) ed Euri Core.

Ogni caso viene rieseguito sulla funzione corrispondente di Euri Core con il
profilo ``EURI_COMPAT`` e con lo stesso regime di orologio della registrazione.
Il confronto e' esatto: valore di ritorno (o eccezione) e, se la funzione
modifica gli argomenti, anche lo stato degli argomenti dopo la chiamata.
Licenza: Apache-2.0.
"""
from __future__ import annotations

import collections
import datetime as dt
import importlib
import json
import pathlib

import pytest

from euri_core.policy import EURI_COMPAT
from euri_core.ports import FixedNowClock, FrozenClock
from euri_core.lang_it.time_parser import ROME

from . import mapping
from .codec import NotReplayable, dec, enc

DATA = pathlib.Path(__file__).parent / "data"
SETS = ["from_tests", "from_tests_frozen_clock", "corpus"]


def _load(set_name):
    cases = []
    for path in sorted((DATA / set_name).glob("*.jsonl")):
        with path.open(encoding="utf-8") as fh:
            cases.extend(json.loads(line) for line in fh)
    return cases


def _resolve(path: str):
    module, _, name = path.rpartition(".")
    return getattr(importlib.import_module(module), name)


def _clock_for(case):
    if case.get("frozen_now"):
        fixed = dt.datetime.fromisoformat(case["frozen_now"].split(" ")[0]).replace(tzinfo=ROME)
        return FixedNowClock(fixed)
    if case.get("clock_state"):
        st = case["clock_state"]
        return FrozenClock(st["t"], st["u"])
    return None


def replay(case) -> str:
    target, wants_policy, wants_clock = mapping.MAPPED[case["function"]]
    fn = _resolve(target)
    inp = dec(case["input"])
    kwargs = dict(inp["kwargs"])
    if wants_policy:
        kwargs["policy"] = EURI_COMPAT
    if wants_clock:
        clock = _clock_for(case)
        if clock is None:
            raise NotReplayable("caso senza regime di orologio")
        kwargs["clock"] = clock
    try:
        out = {"return": enc(fn(*inp["args"], **kwargs))}
    except NotReplayable:
        raise
    except Exception as exc:
        out = {"raise": {"type": type(exc).__name__, "message": str(exc)}}
    if out != case["output"]:
        return "mismatch"
    if case.get("mutates_args"):
        after = enc({"args": inp["args"], "kwargs": inp["kwargs"]})
        if after != case["input_after"]:
            return "mismatch"
    return "match"


@pytest.mark.parametrize("set_name", SETS)
def test_golden_equivalence(set_name):
    results = collections.defaultdict(collections.Counter)
    first_mismatch = {}
    for case in _load(set_name):
        fn = case["function"]
        kind = mapping.classify(fn)
        assert kind != "unclassified", f"funzione golden non classificata: {fn}"
        if kind == "excluded":
            results[fn]["excluded"] += 1
            continue
        try:
            verdict = replay(case)
        except NotReplayable as exc:
            verdict = "not_replayable"
            first_mismatch.setdefault(fn, f"{case['input_key'][:12]} {exc}")
        if verdict == "mismatch":
            first_mismatch.setdefault(fn, case["input_key"][:12])
        results[fn][verdict] += 1
    bad = {fn: dict(c) for fn, c in results.items() if set(c) - {"match", "excluded"}}
    assert not bad, f"{bad}\nprimi casi: {first_mismatch}"


def summary() -> dict:
    """Riepilogo per il rapporto F1 (usato da tools/golden_report.py)."""
    out = {}
    for set_name in SETS:
        counter = collections.Counter()
        per_fn = collections.defaultdict(collections.Counter)
        for case in _load(set_name):
            fn = case["function"]
            if mapping.classify(fn) == "excluded":
                verdict = "excluded"
            else:
                try:
                    verdict = replay(case)
                except NotReplayable:
                    verdict = "not_replayable"
            counter[verdict] += 1
            per_fn[fn][verdict] += 1
        out[set_name] = {"total": dict(counter), "per_function": {k: dict(v) for k, v in per_fn.items()}}
    return out
