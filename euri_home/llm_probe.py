"""Probe delle capacita' di llama-server (F4, §11 e §8.2).

Per ogni funzione: una richiesta minima, la verifica del risultato, l'esito. Le funzioni
di Euri Home dichiarano le capacita' che servono (``FEATURES``); se ne manca una, la
funzione si disattiva da sola e il motivo finisce nel resoconto.

Alcune prove sono **informative**: non spengono nulla, ma decidono una strategia.
- ``cancel_on_disconnect``: se la generazione non si ferma quando il client chiude,
  resta valido il limite di 256 token per chiamata del Dream (§8.2);
- ``prompt_cache``: se il prefisso non resta in cache, si valuta ``--cache-ram`` o il
  salvataggio degli slot;
- ``reasoning_separated``: dice se il ragionamento arriva separato o dentro ``<think>``
  (in tutti e due i casi il client lo toglie dal testo).

Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import json
import threading
import time as _time
from dataclasses import asdict, dataclass, field
from typing import Callable

from euri_core.ports import SYSTEM_CLOCK, Clock, LLMMessage, LLMUnavailable

from .llm_openai import (LLMAuthError, LLMInvalidOutput, OpenAILLM, busy_slots, parse_metrics,
                         wait_idle)

PROBE_VERSION = "f4.1"
DREAM_MAX_TOKENS = 256
CANCEL_TAIL_TOKENS = 16

#: capacita' necessarie per ciascuna funzione di Euri Home
FEATURES: dict[str, frozenset[str]] = {
    "conversazione": frozenset({"health", "chat", "max_tokens"}),
    "estrazione_strutturata": frozenset({"health", "chat", "max_tokens", "json_schema"}),
    "dream": frozenset({"health", "chat", "max_tokens", "json_schema", "slots", "metrics",
                        "parallel_realtime"}),
}
INFORMATIVE = frozenset({"cancel_on_disconnect", "prompt_cache", "reasoning_separated",
                         "deterministic_without_cache", "api_key_enforced", "tool_calling"})

#: strumento finto per sondare il tool-calling nativo (percorso B futuro). Informativo:
#: se il modello non chiama lo strumento, il percorso A deterministico resta la via.
TOOL_PROBE = [{
    "type": "function",
    "function": {
        "name": "leggi_storico_temperatura",
        "description": "Restituisce la temperatura storica aggregata di una stanza.",
        "parameters": {
            "type": "object",
            "properties": {
                "stanza": {"type": "string", "description": "nome della stanza, es. cucina"},
                "giorni": {"type": "integer", "description": "quanti giorni indietro"},
            },
            "required": ["stanza"],
        },
    },
}]

SYS = LLMMessage("system", "Sei l'assistente della casa. Rispondi in italiano, in modo breve.")
LONG_PREFIX = LLMMessage("system", "Sei l'assistente della casa. " + " ".join(
    f"Regola {i}: rispondi in italiano e non inventare dati." for i in range(1, 60)))


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    seconds: float
    informative: bool = False


@dataclass
class ProbeReport:
    version: str
    at: float
    server: dict
    checks: list[Check] = field(default_factory=list)

    def ok(self, name: str) -> bool:
        return any(c.name == name and c.ok for c in self.checks)

    def features(self) -> dict[str, list[str]]:
        """{funzione: capacita' mancanti}; lista vuota = attiva."""
        return {f: sorted(n for n in need if not self.ok(n)) for f, need in FEATURES.items()}

    def strategy(self) -> dict[str, object]:
        return {
            "dream_max_tokens_per_chiamata": DREAM_MAX_TOKENS,
            "cessione_chiude_lo_stream": True,
            "generazione_si_ferma_alla_chiusura": self.ok("cancel_on_disconnect"),
            "prefisso_in_cache": self.ok("prompt_cache"),
            "test_di_regressione_senza_cache": True,
        }

    def to_json(self) -> str:
        d = asdict(self)
        d["features"] = self.features()
        d["strategy"] = self.strategy()
        return json.dumps(d, ensure_ascii=False, sort_keys=True, indent=1)

    def summary_it(self) -> list[str]:
        out = []
        for f, missing in self.features().items():
            out.append(f"{f}: " + ("attiva" if not missing else
                                   "disattivata, manca " + ", ".join(missing)))
        return out


class Prober:
    def __init__(self, llm: OpenAILLM, *, clock: Clock = SYSTEM_CLOCK,
                 monotonic: Callable[[], float] = _time.monotonic, cancel_wait_s: float = 5.0):
        self.llm = llm
        self.clock = clock
        self.mono = monotonic
        self.cancel_wait_s = cancel_wait_s

    def run(self) -> ProbeReport:
        rep = ProbeReport(PROBE_VERSION, self.clock.time(), {})
        steps = [
            ("health", self._health), ("api_key_enforced", self._api_key),
            ("chat", self._chat), ("max_tokens", self._max_tokens),
            ("json_schema", self._json_schema), ("tool_calling", self._tool_calling),
            ("reasoning_separated", self._reasoning),
            ("slots", self._slots), ("metrics", self._metrics),
            ("deterministic_without_cache", self._deterministic),
            ("prompt_cache", self._cache), ("parallel_realtime", self._parallel),
            ("cancel_on_disconnect", self._cancel),
        ]
        for name, fn in steps:
            t0 = self.mono()
            try:
                ok, detail = fn(rep)
            except LLMAuthError as exc:
                ok, detail = False, f"autenticazione: {exc}"
            except LLMUnavailable as exc:
                ok, detail = False, f"non disponibile: {exc}"
            except Exception as exc:                       # una prova rotta non ferma le altre
                ok, detail = False, f"errore {type(exc).__name__}: {exc}"
            rep.checks.append(Check(name, bool(ok), detail, round(self.mono() - t0, 3),
                                    name in INFORMATIVE))
            if name == "health" and not ok:
                break                                       # server spento: inutile insistere
        return rep

    # ------------------------------------------------------------------ prove

    def _health(self, rep):
        h = self.llm.get("/health", auth=False)
        ok = isinstance(h, dict) and h.get("status") == "ok"
        try:
            props = self.llm.get("/props")
            if isinstance(props, dict):
                rep.server = {k: props.get(k) for k in ("build_info", "total_slots", "model_path")
                              if k in props}
        except LLMUnavailable:
            pass
        return ok, json.dumps(h, ensure_ascii=False)[:120]

    def _api_key(self, rep):
        if not self.llm._key:
            return False, "nessuna chiave configurata nel client"
        anon = OpenAILLM(self.llm.cfg, api_key="")
        try:
            anon.complete([SYS, LLMMessage("user", "ok")], max_tokens=1, timeout_s=10)
        except LLMAuthError:
            return True, "senza chiave: rifiutato"
        return False, "il server risponde anche senza chiave"

    def _chat(self, rep):
        r = self.llm.complete([SYS, LLMMessage("user", "Rispondi solo con la parola: pronto")],
                              max_tokens=16, timeout_s=60)
        return bool(r.text), f"{r.text[:40]!r} ({r.finish_reason})"

    def _max_tokens(self, rep):
        r = self.llm.complete([SYS, LLMMessage("user", "Elenca cento nomi di città italiane.")],
                              max_tokens=12, timeout_s=60)
        n = int(r.usage.get("completion_tokens") or 0)
        ok = 0 < n <= 12 and r.finish_reason == "length"
        return ok, f"token generati {n} su 12, fine {r.finish_reason!r}"

    def _json_schema(self, rep):
        schema = {"type": "object", "additionalProperties": False,
                  "properties": {"stanza": {"type": "string", "enum": ["cucina", "sala", "bagno"]},
                                 "gradi": {"type": "integer", "minimum": 5, "maximum": 30}},
                  "required": ["stanza", "gradi"]}
        r = self.llm.complete([SYS, LLMMessage("user", "In cucina ci sono 21 gradi. Rispondi in JSON.")],
                              max_tokens=64, json_schema=schema, timeout_s=60)
        return True, r.text[:80]

    def _tool_calling(self, rep):
        """Il modello emette una tool call nativa (OpenAI 'tools')? Informativo: decide se il
        percorso B (tool-calling) è praticabile oltre al percorso A deterministico."""
        body = self.llm._body(
            [SYS, LLMMessage("user", "Che temperatura ha fatto in cucina negli ultimi 3 giorni?")],
            max_tokens=128, temperature=0.0, json_schema=None, stream=False)
        body["tools"] = TOOL_PROBE
        body["tool_choice"] = "auto"
        conn, resp = self.llm._post_chat(body, 60)
        try:
            data = json.loads(resp.read())
        finally:
            conn.close()
        try:
            choice = data["choices"][0]
            msg = choice.get("message") or {}
        except (KeyError, IndexError, TypeError):
            return False, "risposta non riconosciuta"
        calls = msg.get("tool_calls") or []
        if calls:
            fn = (calls[0].get("function") or {})
            name = fn.get("name", "?")
            args = fn.get("arguments", "")
            ok = name == "leggi_storico_temperatura"
            return ok, f"tool_call nativa: {name}({args[:60]}) finish={choice.get('finish_reason')!r}"
        txt = (msg.get("content") or "")[:80]
        return False, f"nessuna tool_call; il modello ha risposto a testo: {txt!r}"

    def _reasoning(self, rep):
        r = self.llm.complete([SYS, LLMMessage("user", "Quanto fa 2+3? Rispondi col numero.")],
                              max_tokens=64, timeout_s=60)
        leaked = "<think>" in r.text or "</think>" in r.text
        return (not leaked), (f"ragionamento separato ({len(r.reasoning)} caratteri)"
                              if r.reasoning else "nessun ragionamento restituito") + (
                                  "; <think> nel testo!" if leaked else "")

    def _slots(self, rep):
        s = self.llm.get("/slots")
        n = len(s) if isinstance(s, list) else 0
        return n >= 2, f"slot {n} (servono almeno 2: --parallel 2)"

    def _metrics(self, rep):
        m = parse_metrics(self.llm.get("/metrics"))
        key = next((k for k in m if k.endswith("tokens_predicted_total")), None)
        return key is not None, f"{len(m)} metriche" + (f", {key}={m[key]:.0f}" if key else "")

    def _deterministic(self, rep):
        msgs = [SYS, LLMMessage("user", "Descrivi una cucina in una frase.")]
        old = self.llm.cfg
        from dataclasses import replace
        self.llm.cfg = replace(old, cache_prompt=False)
        try:
            a = self.llm.complete(msgs, max_tokens=24, timeout_s=60).text
            b = self.llm.complete(msgs, max_tokens=24, timeout_s=60).text
        finally:
            self.llm.cfg = old
        return a == b, "uguali" if a == b else f"diverse: {a[:30]!r} / {b[:30]!r}"

    def _cache(self, rep):
        msgs = [LONG_PREFIX, LLMMessage("user", "Ciao.")]
        self.llm.complete(msgs, max_tokens=4, timeout_s=60)
        r = self.llm.complete(msgs[:1] + [LLMMessage("user", "Buongiorno.")], max_tokens=4,
                              timeout_s=60)
        t = r.usage.get("timings") or {}
        cached = int(t.get("cache_n") or 0)
        total = cached + int(t.get("prompt_n") or 0)
        return cached > 0, f"token del prompt in cache {cached} su {total}"

    def _parallel(self, rep):
        """Una richiesta in tempo reale non aspetta la fine di una generazione lunga."""
        done = threading.Event()
        result: dict = {}

        def long_gen():
            try:
                result["s"] = self.llm.stream([SYS, LLMMessage("user", "Scrivi un racconto lungo.")],
                                              max_tokens=DREAM_MAX_TOKENS, timeout_s=120)
            except LLMUnavailable as exc:
                result["e"] = exc
            finally:
                done.set()

        th = threading.Thread(target=long_gen, daemon=True)
        th.start()
        t_busy = self.mono()
        while not busy_slots(self.llm.get("/slots")) and self.mono() - t_busy < 10:
            _time.sleep(0.05)
        t0 = self.mono()
        self.llm.complete([SYS, LLMMessage("user", "Rispondi: ok")], max_tokens=4, timeout_s=30)
        rt = self.mono() - t0
        overlapped = not done.is_set()
        done.wait(130)
        if "e" in result:
            return False, f"generazione lunga fallita: {result['e']}"
        return overlapped, (f"risposta in tempo reale in {rt:.2f} s, "
                            + ("mentre l'altra era in corso" if overlapped else
                               "ma solo dopo la fine dell'altra"))

    def _cancel(self, rep):
        """Si chiude lo stream dopo 32 token: il server smette davvero di generare?

        llama-server aggiorna ``tokens_predicted_total`` solo a fine richiesta (verificato
        sul server vero, b13521): si misura quindi il totale della richiesta e si tolgono
        i token gia' ricevuti. Quello che resta e' generato dopo la chiusura."""
        metrics = lambda: next((v for k, v in parse_metrics(self.llm.get("/metrics")).items()  # noqa: E731
                                if k.endswith("tokens_predicted_total")), None)
        m0 = metrics()
        r = self.llm.stream([SYS, LLMMessage("user", "Scrivi un racconto lunghissimo.")],
                            max_tokens=2048, timeout_s=120, should_stop=lambda n: True)
        if r.finish_reason != "interrotto":
            return False, f"lo stream non si e' potuto interrompere ({r.finish_reason})"
        idle = wait_idle(self.llm, timeout_s=self.cancel_wait_s, clock=self.mono)
        if idle is None:
            return False, f"slot ancora occupato dopo {self.cancel_wait_s:.0f} s"
        m1 = metrics()
        for _ in range(5):                       # il contatore puo' arrivare un attimo dopo
            if m0 is None or m1 is None or m1 > m0:
                break
            _time.sleep(0.2)
            m1 = metrics()
        if m0 is None or m1 is None:
            return False, "metriche non disponibili"
        extra = (m1 - m0) - r.tokens
        # pochi token di coda sono normali (erano gia' in volo); di piu' = non si e' fermato
        ok = extra <= CANCEL_TAIL_TOKENS
        return ok, (f"slot libero dopo {idle:.2f} s; token ricevuti {r.tokens}, "
                    f"generati in tutto {m1 - m0:.0f}, dopo la chiusura circa {max(extra, 0):.0f}")


def save_report(store, rep: ProbeReport, *, scope) -> None:
    store.set_meta("probe.llm", rep.to_json(), scope=scope)


def load_report(store, *, scope) -> dict | None:
    raw = store.get_meta("probe.llm", scope=scope)
    return json.loads(raw) if raw else None
