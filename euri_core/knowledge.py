"""Classi di conoscenza: osservazioni, correlazioni, ipotesi, esperimenti (§10 v0.2).

Il codice decide che cosa una conclusione ha il diritto di affermare; il
resoconto non puo' usare parole causali senza un esperimento riuscito.
Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .contracts import KNOWLEDGE_CLASSES, KnowledgeClass

#: Catalogo fisso dei test (regola 4): il modello sceglie, non scrive.
TEST_KINDS = frozenset({
    "threshold_over_period", "before_after_mean", "alternating_days",
    "ratio_estimate", "correlation_sign", "count_events",
})
EXPERIMENT_DESIGNS = frozenset({"before_after", "alternating"})
EXPERIMENT_OUTCOMES = frozenset({"supported", "refuted", "inconclusive"})
MIN_EXPERIMENT_N = 6
MAX_INCONCLUSIVE_REPEATS = 2
REQUIRED_CONTROL = "outdoor_temperature"


@dataclass(frozen=True)
class Conclusion:
    id: str
    knowledge_class: KnowledgeClass
    statement: str
    origins: tuple[str, ...] = ()            # origini primarie (observation)
    n: int | None = None
    period: tuple[float, float] | None = None
    effect: float | None = None              # coefficiente o differenza
    effect_interval: tuple[float, float] | None = None
    confounders: tuple[str, ...] = ()
    controls: tuple[str, ...] = ()
    correlation_refs: tuple[str, ...] = ()
    test_kind: str | None = None
    design: str | None = None
    outcome: str | None = None
    meta: dict = field(default_factory=dict)


def validate_conclusion(c: Conclusion) -> list[str]:
    """Problemi che impediscono di registrare la conclusione (lista vuota = valida)."""
    p: list[str] = []
    if c.knowledge_class not in KNOWLEDGE_CLASSES:
        return [f"classe sconosciuta: {c.knowledge_class}"]
    if c.knowledge_class == "observation":
        if not c.origins:
            p.append("un'osservazione richiede un'origine primaria")
    elif c.knowledge_class == "correlation":
        if not c.n or c.n < 2:
            p.append("serve n >= 2")
        if not c.period:
            p.append("serve il periodo")
        if c.effect is None:
            p.append("serve coefficiente o differenza")
        if not c.confounders:
            p.append("vanno dichiarate le variabili confondenti")
    elif c.knowledge_class == "causal_hypothesis":
        if not c.correlation_refs:
            p.append("un'ipotesi deve riferirsi ad almeno una correlazione")
        if c.test_kind not in TEST_KINDS:
            p.append("serve un test_kind del catalogo")
    elif c.knowledge_class == "experimental_result":
        if c.design not in EXPERIMENT_DESIGNS:
            p.append("serve un disegno prima/dopo o alternato")
        if REQUIRED_CONTROL not in c.controls:
            p.append("serve il controllo per la temperatura esterna")
        if c.effect is None or c.effect_interval is None:
            p.append("serve la dimensione dell'effetto con intervallo")
        if not c.n or c.n < MIN_EXPERIMENT_N:
            p.append(f"servono almeno {MIN_EXPERIMENT_N} osservazioni")
        if c.outcome not in EXPERIMENT_OUTCOMES:
            p.append("esito mancante o non valido")
        if c.test_kind not in TEST_KINDS:
            p.append("serve un test_kind del catalogo")
    return p


_ALLOWED_TRANSITIONS = {
    ("observation", "correlation"),
    ("correlation", "causal_hypothesis"),
    ("causal_hypothesis", "experimental_result"),
}


def can_transition(src: KnowledgeClass, dst: KnowledgeClass, *, has_experiment: bool = False) -> bool:
    """Regola 1: una correlazione non diventa mai causale da sola."""
    if (src, dst) not in _ALLOWED_TRANSITIONS:
        return False
    if dst == "experimental_result":
        return has_experiment
    return True


def may_repeat_experiment(inconclusive_attempts: int) -> bool:
    """Regola 3: un esperimento inconcludente non si ripete piu' di 2 volte."""
    return inconclusive_attempts < MAX_INCONCLUSIVE_REPEATS


_CAUSAL_WORDS = re.compile(
    r"\b(?:caus[aeiano]\w*|provoc\w*|fa(?:nno)?\s+risparmiare|ha(?:nno)?\s+fatto\s+risparmiare|"
    r"verificat[oaie])\b",
    re.IGNORECASE,
)


def check_report_language(text: str, used: list[Conclusion]) -> list[str]:
    """Regola 5: parole causali solo con un ``experimental_result`` riuscito."""
    if not _CAUSAL_WORDS.search(text or ""):
        return []
    supported = any(
        c.knowledge_class == "experimental_result" and c.outcome == "supported" and not validate_conclusion(c)
        for c in used
    )
    if supported:
        return []
    return [f"linguaggio causale non ammesso: {m.group(0)!r}" for m in _CAUSAL_WORDS.finditer(text)]


_TEMPLATES = {
    "observation": "{statement}",
    "correlation": "{statement} (associazione, non causa)",
    "causal_hypothesis": "Ipotesi: {statement}",
    "experimental_result": "Verificato: {statement}",
}


def render(c: Conclusion) -> str:
    """Formula ammessa per la classe; un esperimento non riuscito non dice 'verificato'."""
    if c.knowledge_class == "experimental_result" and c.outcome != "supported":
        return f"Esperimento {'non concluso' if c.outcome == 'inconclusive' else 'smentito'}: {c.statement}"
    return _TEMPLATES[c.knowledge_class].format(statement=c.statement)
