"""Reti di sicurezza statiche su euri_home (§5 difesa 7, §7).

1. Niente esecuzione di codice generato anche nell'applicazione.
2. Rete aggiuntiva AST: ogni istruzione SQL dello store che tocca una tabella con dati
   nomina ``scope``. Non sostituisce i test comportamentali di tests/store.
"""
from __future__ import annotations

import ast
import pathlib
import re

from euri_home.store_sqlite import DATA_TABLES

APP = pathlib.Path(__file__).resolve().parents[2] / "euri_home"
FILES = sorted(APP.rglob("*.py"))
PERCEZIONE = [APP.parent / "xavier" / "ha_perception" / f for f in ("ha_read.py", "ha_service.py")]
FORBIDDEN_CALLS = {"exec", "eval", "compile", "__import__"}
FORBIDDEN_MODULES = {"subprocess", "importlib", "runpy", "pickle", "marshal", "ctypes", "shelve"}
TABLE_RE = re.compile(r"\b(?:FROM|INTO|UPDATE|JOIN)\s+([a-z_]+)", re.IGNORECASE)
SQL_RE = re.compile(r"^\s*(SELECT|INSERT|UPDATE|DELETE)\b", re.IGNORECASE)


def _tree(path):
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def test_no_codegen_in_app():
    problems = []
    for path in FILES:
        for node in ast.walk(_tree(path)):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                    and node.func.id in FORBIDDEN_CALLS:
                problems.append(f"{path.name}:{node.lineno} {node.func.id}()")
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names = [node.module]
            problems += [f"{path.name}:{node.lineno} import {n}" for n in names
                         if n.split(".")[0] in FORBIDDEN_MODULES]
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) \
                    and (node.value.id, node.attr) in {("os", "system"), ("os", "popen")}:
                problems.append(f"{path.name}:{node.lineno} os.{node.attr}")
    assert not problems, problems


def _sql_strings(path):
    for node in ast.walk(_tree(path)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.lineno, node.value
        elif isinstance(node, ast.JoinedStr):
            text = "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values)
            yield node.lineno, text


def test_every_data_statement_names_scope():
    path = APP / "store_sqlite.py"
    seen, problems = 0, []
    for lineno, text in _sql_strings(path):
        if not SQL_RE.match(text):
            continue
        tables = {t.lower() for t in TABLE_RE.findall(text)} & set(DATA_TABLES)
        if not tables:
            continue
        seen += 1
        if "scope" not in text:
            problems.append(f"riga {lineno}: {text[:70]!r}")
    assert seen >= 40 and not problems, problems


# ------------------------------------------------------------- sola lettura (F3)

WRITE_MARKERS = ("call_service", "/api/services", "fire_event", "set_state", "/api/events",
                 "/api/config/", "execute_script", "subscribe_trigger")


def _docstrings(tree):
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                out.add(id(body[0].value))
    return out


def test_app_code_is_read_only_towards_home_assistant():
    problems = []
    assert all(p.exists() for p in PERCEZIONE)
    for path in FILES + PERCEZIONE:              # anche chi legge la casa dallo Xavier
        tree = _tree(path)
        docs = _docstrings(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
                if node.value.upper() in ("PUT", "DELETE", "PATCH") or (
                        node.value.upper() == "POST" and path.name != "llm_openai.py"):
                    problems.append(f"{path.name}:{node.lineno} metodo {node.value}")
                for m in WRITE_MARKERS:
                    if m in node.value:
                        problems.append(f"{path.name}:{node.lineno} {m!r}")
            if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "Request":
                for kw in node.keywords:
                    if kw.arg == "method" and not (isinstance(kw.value, ast.Constant)
                                                   and kw.value.value == "GET"):
                        problems.append(f"{path.name}:{node.lineno} Request non GET")
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) \
                    and node.value.id == "yaml" and node.attr in ("load", "unsafe_load",
                                                                   "full_load", "load_all"):
                problems.append(f"{path.name}:{node.lineno} yaml.{node.attr}")
    assert not problems, problems


def test_series_statements_name_scope_too():
    path = APP / "store_series.py"
    seen, problems = 0, []
    for lineno, text in _sql_strings(path):
        if SQL_RE.match(text) and ({t.lower() for t in TABLE_RE.findall(text)} & set(DATA_TABLES)):
            seen += 1
            if "scope" not in text:
                problems.append(f"riga {lineno}: {text[:70]!r}")
    assert seen >= 15 and not problems, problems


def _imports(path):
    out = set()
    for node in ast.walk(_tree(path)):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            out.add("." * node.level + (node.module or ""))
    return out


def test_model_and_home_assistant_never_meet():
    """Il modello non parla mai con HA (fino a F7 le azioni non esistono): il client del
    modello non importa niente di HA, e il client di HA niente del modello."""
    llm_side = [APP / "llm_openai.py", APP / "llm_probe.py"]
    ha_side = [APP / "ha" / "client.py", APP / "ingest.py", APP / "report.py",
               *sorted((APP / "analyses").glob("*.py"))]
    problems = []
    for f in llm_side:
        for m in _imports(f):
            if "ha" in m.split(".") or m.endswith(("ingest", "report", "catalog")) or "analyses" in m:
                problems.append(f"{f.name} importa {m}")
    for f in ha_side:
        for m in _imports(f):
            if "llm" in m:
                problems.append(f"{f.relative_to(APP)} importa {m}")
    assert not problems, problems
    src = (APP / "llm_openai.py").read_text()
    assert src.count('"POST"') == 2 and src.count('_open("POST", CHAT_PATH') == 1 and 'CHAT_PATH = "/v1/chat/completions"' in src
