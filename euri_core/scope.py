"""Confine durevole tra la memoria della casa e gli scenari sperimentali.

Derivato da Euri ``core/memory_scope.py`` (commit f59ad17), Apache-2.0.
Modifiche per Euri Home:
- rimossi stato attivo su Redis (``active_scope_state``, ``start/stop_experiment``)
  e sintassi RediSearch (``redis_tag_value``, ``scope_clause``): lo scope attivo
  appartiene all'applicazione e l'isolamento allo store SQLite (§5, F2);
- radice e prefisso degli esperimenti presi dal profilo (``Policy``);
- aggiunto il tipo validato ``Scope`` richiesto dal contratto MemoryStore (§3.1).
"""
from __future__ import annotations

import contextlib
import contextvars
import re
import unicodedata
from dataclasses import dataclass

from .policy import DEFAULT_POLICY, Policy

INVALID_SCOPE = "invalid_scope"
DEFAULT_EXPERIMENT_TTL_SECONDS = 24 * 3600
_SLUG_RE = r"[a-z0-9]+(?:_[a-z0-9]+)*"

_CURRENT_SCOPE: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "euri_core_memory_scope", default=None,
)
_START_RE = re.compile(
    r"^\s*(?:euri[\s,;:!-]*)?"
    r"(?:inizia|avvia|apri|attiva|cominciamo|facciamo)\s+"
    r"(?:una\s+)?(?:sessione\s+)?(?:sperimentale|di\s+test|test)\b"
    r"(?:\s+(?:chiamata|denominata|nome|su|per|:|-)\s*)?(?P<label>.*)$",
    re.IGNORECASE,
)
_STOP_RE = re.compile(
    r"^\s*(?:euri[\s,;:!-]*)?"
    r"(?:chiudi|termina|concludi|ferma|esci\s+dalla|disattiva)\s+"
    r"(?:la\s+)?(?:sessione\s+)?(?:sperimentale|di\s+test|test)\b",
    re.IGNORECASE,
)
_STATUS_RE = re.compile(
    r"^\s*(?:euri[\s,;:!-]*)?"
    r"(?:in\s+che\s+modalit[aà]\s+(?:di\s+memoria\s+)?(?:sei|siamo)|"
    r"qual\s+[eè]\s+lo\s+scope|stato\s+della\s+sessione\s+sperimentale)\s*[?.!]*$",
    re.IGNORECASE,
)


class ScopeViolation(Exception):
    """Uno scope non valido o diverso da quello dell'istanza."""


def normalize_scope(value: str | None, *, policy: Policy = DEFAULT_POLICY) -> str:
    """Normalizza solo valori gia' canonici; il resto va in quarantena.

    ``None``/vuoto resta lo scope radice (documenti legacy). La trasformazione di
    un'etichetta umana in slug appartiene esclusivamente a :func:`experiment_scope`.
    """
    raw = str(value or "").strip().lower()
    if not raw or raw == policy.root_scope:
        return policy.root_scope
    prefix = policy.experiment_prefix
    if re.fullmatch(re.escape(prefix) + _SLUG_RE, raw):
        suffix = raw[len(prefix):]
        return raw if len(suffix) <= 64 else INVALID_SCOPE
    return INVALID_SCOPE


def experiment_scope(label: str, *, policy: Policy = DEFAULT_POLICY) -> str:
    normalized = unicodedata.normalize("NFKD", str(label or ""))
    ascii_label = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "_", ascii_label)
    slug = re.sub(r"_+", "_", slug).strip("_")[:64]
    if not slug:
        raise ValueError("serve un nome per la sessione sperimentale")
    return f"{policy.experiment_prefix}{slug}"


def scope_of(document: dict | None, *, policy: Policy = DEFAULT_POLICY) -> str:
    if not isinstance(document, dict):
        return policy.root_scope
    return normalize_scope(document.get("memory_scope"), policy=policy)


def is_experimental(scope: str | None, *, policy: Policy = DEFAULT_POLICY) -> bool:
    return normalize_scope(scope, policy=policy).startswith(policy.experiment_prefix)


def current_scope(*, policy: Policy = DEFAULT_POLICY) -> str:
    return normalize_scope(_CURRENT_SCOPE.get(), policy=policy)


def bind_memory_scope(scope: str | None, *, policy: Policy = DEFAULT_POLICY) -> str:
    normalized = normalize_scope(scope, policy=policy)
    _CURRENT_SCOPE.set(normalized)
    return normalized


@contextlib.contextmanager
def use_memory_scope(scope: str | None, *, policy: Policy = DEFAULT_POLICY):
    token = _CURRENT_SCOPE.set(normalize_scope(scope, policy=policy))
    try:
        yield current_scope(policy=policy)
    finally:
        _CURRENT_SCOPE.reset(token)


@dataclass(frozen=True)
class ScopeCommand:
    action: str
    label: str = ""


def parse_scope_command(text: str) -> ScopeCommand | None:
    value = str(text or "").strip()
    if not value:
        return None
    if _STOP_RE.match(value):
        return ScopeCommand("stop")
    if _STATUS_RE.match(value):
        return ScopeCommand("status")
    match = _START_RE.match(value)
    if not match:
        return None
    label = (match.group("label") or "").strip(" .,:;-")
    return ScopeCommand("start", label=label)


def derive_scope(documents: list[dict], *, policy: Policy = DEFAULT_POLICY) -> str | None:
    """Scope comune oppure None: i derivati cross-scope falliscono chiusi."""
    scopes = {scope_of(d, policy=policy) for d in documents if isinstance(d, dict)}
    if len(scopes) != 1 or INVALID_SCOPE in scopes:
        return None
    return next(iter(scopes))


# ------------------------------------------------------------- tipo validato (§3.1)

@dataclass(frozen=True)
class Scope:
    """Scope gia' validato. Costruirne uno non valido solleva ScopeViolation."""

    value: str

    def __post_init__(self):
        validate_scope(self.value)

    @property
    def is_experiment(self) -> bool:
        return self.value != DEFAULT_POLICY.root_scope

    @property
    def file_stem(self) -> str:
        """Nome del file SQLite dedicato (§5, difesa 1): ``home``, ``home_experiment_x``."""
        return self.value.replace(":", "_")

    def __str__(self) -> str:
        return self.value


HOME_SCOPE_VALUE = DEFAULT_POLICY.root_scope


def validate_scope(value: str) -> str:
    """Accetta solo valori gia' canonici del profilo casa: niente ripuliture."""
    if not isinstance(value, str) or normalize_scope(value) != value:
        raise ScopeViolation(f"scope non valido: {value!r}")
    return value


def home_scope() -> Scope:
    return Scope(HOME_SCOPE_VALUE)


def require_same_scope(expected: Scope, given: Scope) -> None:
    """Controllo da chiamare *prima* di toccare il database (§3.1)."""
    if not isinstance(given, Scope) or given != expected:
        raise ScopeViolation(f"scope {given!r} diverso da quello dell'istanza {expected.value!r}")
