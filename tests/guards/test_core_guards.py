"""Reti di sicurezza statiche su euri_core (§0 e §7 della v0.2).

1. Niente esecuzione di codice generato: nessuna chiamata a exec, eval, compile,
   __import__, subprocess, os.system, importlib, pickle.loads o runpy.
2. Purezza: euri_core non importa I/O, rete, archivi o il modello.
3. Niente lettura diretta dell'orologio o di uuid casuali fuori da ports.py.
"""
from __future__ import annotations

import ast
import pathlib

CORE = pathlib.Path(__file__).resolve().parents[2] / "euri_core"
FILES = sorted(CORE.rglob("*.py"))

FORBIDDEN_CALLS = {"exec", "eval", "compile", "__import__"}
FORBIDDEN_ATTR_CALLS = {("os", "system"), ("pickle", "loads"), ("pickle", "load"),
                        ("os", "popen"), ("marshal", "loads")}
FORBIDDEN_MODULES = {
    "subprocess", "importlib", "runpy", "pickle", "marshal", "ctypes",
    "socket", "http", "urllib", "requests", "httpx", "aiohttp", "websockets",
    "sqlite3", "redis", "ollama", "numpy", "torch", "loguru", "config",
    "shutil", "tempfile",
}
CLOCK_ALLOWED = {"ports.py"}


def _tree(path):
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def test_files_found():
    assert len(FILES) >= 14


def test_no_codegen_calls():
    problems = []
    for path in FILES:
        for node in ast.walk(_tree(path)):
            if isinstance(node, ast.Call):
                f = node.func
                if isinstance(f, ast.Name) and f.id in FORBIDDEN_CALLS:
                    problems.append(f"{path.name}:{node.lineno} {f.id}()")
                if (isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name)
                        and (f.value.id, f.attr) in FORBIDDEN_ATTR_CALLS):
                    problems.append(f"{path.name}:{node.lineno} {f.value.id}.{f.attr}()")
    assert not problems, problems


def test_no_io_or_model_imports():
    problems = []
    for path in FILES:
        for node in ast.walk(_tree(path)):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            for n in names:
                if n.split(".")[0] in FORBIDDEN_MODULES:
                    problems.append(f"{path.name}:{node.lineno} import {n}")
    assert not problems, problems


def test_no_open_calls():
    for path in FILES:
        for node in ast.walk(_tree(path)):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id != "open", f"{path.name}:{node.lineno} open()"


def test_clock_and_randomness_only_through_ports():
    problems = []
    for path in FILES:
        if path.name in CLOCK_ALLOWED:
            continue
        for node in ast.walk(_tree(path)):
            if isinstance(node, ast.Import):
                for a in node.names:
                    if a.name in {"time", "uuid", "random", "secrets"}:
                        problems.append(f"{path.name}:{node.lineno} import {a.name}")
            if isinstance(node, ast.Attribute) and node.attr in {"now", "utcnow", "today"}:
                if isinstance(node.value, ast.Name) and node.value.id in {"datetime", "date"}:
                    problems.append(f"{path.name}:{node.lineno} {node.value.id}.{node.attr}")
    assert not problems, problems
