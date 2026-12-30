"""Client verso llama-server (API compatibile OpenAI), porta ``LLMClient`` (F4, §9).

- un solo endpoint di scrittura: ``POST /v1/chat/completions`` verso il server del
  modello; tutto il resto (``/health``, ``/slots``, ``/metrics``, ``/v1/models``) e' GET;
- questo modulo non conosce Home Assistant e non importa il suo client (guardia AST);
- la chiave si legge da un file con permessi 600 e non compare mai in messaggi o ``repr``;
- ``max_tokens`` sempre inviato; se il server lo supera la risposta e' marcata;
- con ``json_schema`` si chiede la grammatica al server **e** si valida in Python con
  ``jsonschema``: un solo nuovo tentativo, poi ``LLMInvalidOutput``;
- il ragionamento (``reasoning_content`` o un blocco ``<think>``) viene separato e
  restituito a parte: non entra mai nel testo (§9);
- streaming con interruzione: il chiamante puo' chiudere lo stream (cessione al tempo
  reale, §8.2); la chiusura della connessione e' l'unico segnale disponibile.

Errori di rete, timeout e 5xx diventano ``LLMUnavailable``: il chiamante passa al
percorso deterministico. Nessun nuovo tentativo automatico sulla rete: un modello
lento non va martellato, e il tempo reale ha comunque un timeout breve.

Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import http.client
import json
import os
import pathlib
import re
import time as _time
import urllib.error
import urllib.parse
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

import jsonschema

from euri_core.ports import LLMMessage, LLMResponse, LLMUnavailable

CHAT_PATH = "/v1/chat/completions"
GET_ALLOWED = ("/health", "/slots", "/metrics", "/v1/models", "/props")
REALTIME_TIMEOUT_S = 30.0
DREAM_TIMEOUT_S = 120.0
_THINK_RE = re.compile(r"<think>(.*?)</think>\s*", re.S)


class LLMAuthError(LLMUnavailable):
    """Chiave mancante, rifiutata o con permessi del file troppo larghi."""


class LLMInvalidOutput(LLMUnavailable):
    """Uscita non conforme allo schema anche al secondo tentativo."""


def read_secret(path: str | os.PathLike) -> str:
    p = pathlib.Path(path).expanduser()
    try:
        mode = p.stat().st_mode & 0o777
    except FileNotFoundError as exc:
        raise LLMAuthError(f"file della chiave inesistente: {p}") from exc
    if mode & 0o077:
        raise LLMAuthError(f"permessi del file della chiave troppo larghi ({oct(mode)}): servono 600")
    value = p.read_text().strip()
    if not value:
        raise LLMAuthError("file della chiave vuoto")
    return value


@dataclass(frozen=True)
class LLMConfig:
    base_url: str = "http://127.0.0.1:8080"
    api_key_file: str | None = "~/.llama_api_key"
    model: str = "euri"
    cache_prompt: bool = True          # i test di regressione lo spengono (§9)
    chat_template_kwargs: dict | None = None   # es. {"enable_thinking": False}, dipende dal modello
    extra: dict = field(default_factory=dict)  # parametri llama-server in piu', es. n_predict

    def __repr__(self) -> str:                 # niente percorsi o chiavi nei log
        return f"LLMConfig(base_url={self.base_url!r}, model={self.model!r})"


@dataclass
class StreamResult:
    text: str
    reasoning: str
    finish_reason: str            # "stop", "length" oppure "interrotto"
    tokens: int


class OpenAILLM:
    """Implementazione di ``LLMClient`` per llama-server."""

    def __init__(self, cfg: LLMConfig = LLMConfig(), *, api_key: str | None = None):
        u = urllib.parse.urlsplit(cfg.base_url)
        if u.scheme not in ("http", "https") or not u.hostname or u.path not in ("", "/"):
            raise ValueError("base_url deve essere http(s)://host:porta senza percorso")
        self.cfg = cfg
        self._u = u
        self._key = api_key if api_key is not None else (
            read_secret(cfg.api_key_file) if cfg.api_key_file else None)
        self.stats = {"requests": 0, "failures": 0, "invalid_json": 0, "over_max_tokens": 0}

    def __repr__(self) -> str:
        return f"OpenAILLM({self.cfg.base_url!r})"

    # -------------------------------------------------------------- trasporto

    def _conn(self, timeout: float) -> http.client.HTTPConnection:
        cls = http.client.HTTPSConnection if self._u.scheme == "https" else http.client.HTTPConnection
        return cls(self._u.hostname, self._u.port, timeout=timeout)

    def _headers(self, auth: bool = True) -> dict:
        h = {"Content-Type": "application/json", "Accept": "application/json"}
        if auth and self._key:
            h["Authorization"] = "Bearer " + self._key
        return h

    def _open(self, method: str, path: str, body: dict | None, timeout: float, auth: bool = True):
        if not ((method == "POST" and path == CHAT_PATH) or
                (method == "GET" and path.split("?")[0] in GET_ALLOWED)):
            raise ValueError(f"richiesta non ammessa verso il modello: {method} {path}")
        self.stats["requests"] += 1
        conn = self._conn(timeout)
        try:
            data = json.dumps(body).encode() if body is not None else None
            conn.request(method, path, body=data, headers=self._headers(auth))
            resp = conn.getresponse()
        except (OSError, http.client.HTTPException) as exc:
            conn.close()
            self.stats["failures"] += 1
            raise LLMUnavailable(f"modello non raggiungibile: {type(exc).__name__}") from None
        if resp.status in (401, 403):
            conn.close()
            raise LLMAuthError(f"chiave rifiutata dal modello (HTTP {resp.status})")
        if resp.status >= 400:
            detail = resp.read(300).decode("utf-8", "replace")
            conn.close()
            self.stats["failures"] += 1
            raise LLMUnavailable(f"HTTP {resp.status} dal modello: {detail[:200]}")
        return conn, resp

    def _post_chat(self, body: dict, timeout: float):
        return self._open("POST", CHAT_PATH, body, timeout)

    def get(self, path: str, *, timeout: float = 5.0, auth: bool = True) -> Any:
        conn, resp = self._open("GET", path, None, timeout, auth)
        try:
            raw = resp.read()
        except (OSError, http.client.HTTPException) as exc:
            raise LLMUnavailable(f"risposta interrotta: {type(exc).__name__}") from None
        finally:
            conn.close()
        ctype = resp.getheader("Content-Type", "")
        if "json" in ctype:
            return json.loads(raw)
        return raw.decode("utf-8", "replace")

    # --------------------------------------------------------------- richiesta

    def _body(self, messages, max_tokens, temperature, json_schema, stream) -> dict:
        body: dict[str, Any] = {
            "model": self.cfg.model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "max_tokens": int(max_tokens), "temperature": float(temperature),
            "cache_prompt": self.cfg.cache_prompt, "stream": stream,
        }
        if json_schema is not None:
            body["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": "risposta", "schema": json_schema}}
        if self.cfg.chat_template_kwargs:
            body["chat_template_kwargs"] = dict(self.cfg.chat_template_kwargs)
        body.update(self.cfg.extra)
        if stream:
            body["stream_options"] = {"include_usage": True}
        return body

    @staticmethod
    def _split_reasoning(content: str, reasoning: str) -> tuple[str, str]:
        found = _THINK_RE.findall(content or "")
        if found:
            reasoning = (reasoning + "\n" if reasoning else "") + "\n".join(f.strip() for f in found)
            content = _THINK_RE.sub("", content)
        if "<think>" in (content or ""):           # ragionamento troncato da max_tokens
            head, _, tail = content.partition("<think>")
            reasoning = (reasoning + "\n" if reasoning else "") + tail.strip()
            content = head
        return (content or "").strip(), reasoning.strip()

    def _once(self, messages, max_tokens, temperature, json_schema, timeout_s) -> LLMResponse:
        body = self._body(messages, max_tokens, temperature, json_schema, False)
        conn, resp = self._post_chat(body, timeout_s)
        try:
            raw = resp.read()
        except (OSError, http.client.HTTPException) as exc:
            self.stats["failures"] += 1
            raise LLMUnavailable(f"risposta interrotta: {type(exc).__name__}") from None
        finally:
            conn.close()
        try:
            data = json.loads(raw)
            choice = data["choices"][0]
            msg = choice.get("message") or {}
        except (ValueError, KeyError, IndexError, TypeError):
            self.stats["failures"] += 1
            raise LLMUnavailable("risposta del modello non riconosciuta") from None
        text, reasoning = self._split_reasoning(msg.get("content") or "",
                                                msg.get("reasoning_content") or "")
        usage = dict(data.get("usage") or {})
        if "timings" in data:
            usage["timings"] = data["timings"]
        if int(usage.get("completion_tokens") or 0) > max_tokens:
            self.stats["over_max_tokens"] += 1
            usage["over_max_tokens"] = True
        return LLMResponse(text=text, reasoning=reasoning,
                           finish_reason=str(choice.get("finish_reason") or ""), usage=usage)

    def complete(self, messages: list[LLMMessage], *, max_tokens: int, temperature: float = 0.0,
                 json_schema: dict | None = None, timeout_s: float = REALTIME_TIMEOUT_S
                 ) -> LLMResponse:
        if max_tokens <= 0:
            raise ValueError("max_tokens deve essere positivo")
        tries = 2 if json_schema is not None else 1
        last = ""
        for _ in range(tries):
            r = self._once(messages, max_tokens, temperature, json_schema, timeout_s)
            if json_schema is None:
                return r
            try:
                jsonschema.validate(json.loads(r.text), json_schema)
                return r
            except (ValueError, jsonschema.ValidationError) as exc:
                self.stats["invalid_json"] += 1
                last = type(exc).__name__
        raise LLMInvalidOutput(f"uscita non conforme allo schema dopo {tries} tentativi ({last})")

    # --------------------------------------------------------------- streaming

    def stream(self, messages: list[LLMMessage], *, max_tokens: int, temperature: float = 0.0,
               timeout_s: float = DREAM_TIMEOUT_S, on_token: Callable[[str], None] | None = None,
               should_stop: Callable[[int], bool] | None = None, check_every: int = 32
               ) -> StreamResult:
        """Genera in streaming; ogni ``check_every`` token chiede a ``should_stop`` se
        cedere. Se cede, chiude la connessione e restituisce ``interrotto``."""
        body = self._body(messages, max_tokens, temperature, None, True)
        conn, resp = self._post_chat(body, timeout_s)
        parts, think, n, finish = [], [], 0, ""
        try:
            for event in _sse(resp):
                if event == "[DONE]":
                    break
                try:
                    data = json.loads(event)
                except ValueError:
                    continue
                for ch in data.get("choices") or []:
                    delta = ch.get("delta") or {}
                    if delta.get("reasoning_content"):
                        think.append(delta["reasoning_content"])
                        n += 1
                    if delta.get("content"):
                        parts.append(delta["content"])
                        n += 1
                        if on_token:
                            on_token(delta["content"])
                    if ch.get("finish_reason"):
                        finish = ch["finish_reason"]
                if should_stop and n and n % check_every == 0 and should_stop(n):
                    finish = "interrotto"
                    break
        except (OSError, http.client.HTTPException) as exc:
            self.stats["failures"] += 1
            raise LLMUnavailable(f"stream interrotto dal server: {type(exc).__name__}") from None
        finally:
            conn.close()                         # l'unico modo di dire al server "basta"
        text, reasoning = self._split_reasoning("".join(parts), "".join(think))
        return StreamResult(text, reasoning, finish or "stop", n)


def _sse(resp) -> Iterator[str]:
    for raw in resp:
        line = raw.decode("utf-8", "replace").strip()
        if line.startswith("data:"):
            yield line[5:].strip()


def parse_metrics(text: str) -> dict[str, float]:
    """Formato Prometheus di ``/metrics`` -> {nome: valore} (etichette ignorate)."""
    out: dict[str, float] = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        name, _, value = line.rpartition(" ")
        name = name.split("{")[0].strip()
        try:
            out[name] = float(value)
        except ValueError:
            continue
    return out


def busy_slots(slots: Any, *, exclude: int | None = None) -> list[int]:
    """Slot occupati secondo ``GET /slots`` (campo ``is_processing``)."""
    if not isinstance(slots, list):
        return []
    return [int(s.get("id", i)) for i, s in enumerate(slots)
            if isinstance(s, dict) and s.get("is_processing") and s.get("id", i) != exclude]


def wait_idle(llm: OpenAILLM, *, timeout_s: float, poll_s: float = 0.2,
              clock: Callable[[], float] = _time.monotonic, sleep=_time.sleep) -> float | None:
    """Secondi impiegati perche' nessuno slot sia occupato, ``None`` se non succede."""
    t0 = clock()
    while clock() - t0 <= timeout_s:
        if not busy_slots(llm.get("/slots")):
            return clock() - t0
        sleep(poll_s)
    return None
