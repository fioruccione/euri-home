"""Principio permanente: il controllo manuale degli abitanti ha sempre la precedenza.

Introdotto il 17/12/2026. Conseguenze nel codice:

1. ogni cambio di un'entita' viene classificato per origine (persona, automazione di
   HA, Euri, dispositivo, sconosciuta);
2. dopo un intervento manuale su un'entita', Euri non agisce su di essa per un
   periodo di rispetto e non propone di annullarlo;
3. un'origine **sconosciuta** conta come manuale: nel dubbio vince la persona;
4. anche finito il periodo di rispetto, Euri puo' solo **proporre** (CONFIRM, §6.2):
   non ripristina mai da solo un valore scelto da una persona.

In F3 (sola lettura) il modulo serve a riconoscere e riportare gli interventi manuali;
la decisione ``may_euri_act`` sara' usata dall'Action Controller in F5.

Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Literal

Origin = Literal["manuale", "automazione", "euri", "dispositivo", "sconosciuta"]
MANUAL_LIKE: frozenset[str] = frozenset({"manuale", "dispositivo", "sconosciuta"})
DEFAULT_HOLD_S = 6 * 3600.0


@dataclass(frozen=True)
class Change:
    entity_id: str
    ts: float
    origin: Origin
    what: str = ""                # es. "temperature 20 -> 19"


def classify_origin(*, user_id: str | None = None, parent_id: str | None = None,
                    context_event_type: str | None = None, euri_user_ids: Iterable[str] = (),
                    automation_context: bool = False, physical_device: bool = False) -> Origin:
    """Origine di un cambio dai dati di contesto di HA.

    - ``user_id`` di Euri: ``euri``; altro ``user_id`` senza genitore: ``manuale``
      (app, pannello, comando vocale di una persona);
    - genitore, evento ``automation_triggered``/``script_started`` o contesto noto di
      un'automazione: ``automazione``;
    - nessun contesto su un dispositivo azionabile anche fuori da HA (valvola, presa):
      ``dispositivo``, cioe' il dispositivo stesso, la sua app o un suo timer interno;
    - altrimenti ``sconosciuta``.
    """
    if user_id and user_id in set(euri_user_ids):
        return "euri"
    if context_event_type in ("automation_triggered", "script_started") or automation_context:
        return "automazione"
    if user_id and not parent_id:
        return "manuale"
    if parent_id:
        return "automazione"
    if physical_device:
        return "dispositivo"
    return "sconosciuta"


@dataclass(frozen=True)
class PrecedenceDecision:
    allowed: bool
    reason: str
    hold_until: float | None = None
    may_execute_without_confirm: bool = False      # sempre False: Euri propone, non impone


def may_euri_act(entity_id: str, changes: Iterable[Change], now: float, *,
                 hold_s: float = DEFAULT_HOLD_S) -> PrecedenceDecision:
    """Euri puo' proporre un'azione su ``entity_id``? Mai contro un intervento recente."""
    manual = [c for c in changes if c.entity_id == entity_id and c.origin in MANUAL_LIKE
              and c.ts <= now]
    if manual:
        last = max(manual, key=lambda c: c.ts)
        until = last.ts + hold_s
        if now < until:
            who = "una persona" if last.origin == "manuale" else f"origine {last.origin}"
            return PrecedenceDecision(False, f"intervento manuale recente ({who})", until)
    return PrecedenceDecision(True, "nessun intervento manuale nel periodo di rispetto")
