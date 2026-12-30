"""Client Home Assistant in sola lettura (F3).

Sola lettura per costruzione, non per disciplina:

- REST: il metodo e' sempre ``GET`` e il percorso deve stare in ``REST_ALLOWED``;
- websocket: solo i comandi di ``WS_ALLOWED`` (tutti di lettura). ``call_service``,
  ``fire_event``, ``config/*`` e simili vengono rifiutati prima di aprire la connessione;
- il token si legge da un file con permessi 600 e non compare mai in messaggi,
  eccezioni o ``repr``.

Interruzioni: timeout su ogni operazione, nuovi tentativi con attesa crescente solo
per errori di rete o 5xx, nessun nuovo tentativo per errori di autenticazione o di
richiesta, e un interruttore (circuit breaker) che dopo troppi errori consecutivi
smette di bussare per un po'. HA continua a funzionare comunque: Euri Home non e'
mai nel percorso critico della casa.

Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import json
import os
import pathlib
import time as _time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

from euri_core.ports import SYSTEM_CLOCK, Clock

REST_ALLOWED = ("/api/", "/api/config", "/api/states", "/api/history/period", "/api/logbook")
#: Prefissi che ammettono un seguito ``/<qualcosa>`` (entita' o istante di partenza).
REST_WITH_SUFFIX = ("/api/states", "/api/history/period", "/api/logbook")
WS_ALLOWED = frozenset({
    "get_states", "get_config", "recorder/list_statistic_ids",
    "recorder/statistics_during_period", "history/history_during_period", "logbook/get_events",
})


class HAError(RuntimeError):
    """Errore verso Home Assistant. Il messaggio non contiene mai il token."""


class HAUnavailable(HAError):
    """Rete, timeout, 5xx o interruttore aperto: si puo' riprovare piu' tardi."""


class HAAuthError(HAError):
    """Token mancante, rifiutato o con permessi del file troppo larghi: non si riprova."""


class HARequestError(HAError):
    """Richiesta sbagliata (4xx, risposta non valida): non si riprova."""


class ReadOnlyViolation(HAError):
    """Tentativo di uscire dalla sola lettura: bloccato prima di contattare HA."""


@dataclass(frozen=True)
class HAConfig:
    base_url: str = "http://homeassistant.local:8123"
    token_file: str = "~/.ha_token"
    timeout_s: float = 20.0
    retries: int = 3
    backoff_s: float = 2.0
    backoff_max_s: float = 30.0
    breaker_threshold: int = 5
    breaker_cooldown_s: float = 120.0
    ws_max_bytes: int = 64 * 1024 * 1024


def rest_path_allowed(path: str) -> bool:
    """``/api/`` esatto, oppure uno dei prefissi ammessi seguito da niente o da ``/...``."""
    if not path.startswith("/api/") or ".." in path or "?" in path or "#" in path:
        return False
    if path in REST_ALLOWED:
        return True
    return any(path.startswith(p + "/") for p in REST_WITH_SUFFIX)


def read_token(path: str) -> str:
    p = pathlib.Path(os.path.expanduser(path))
    try:
        mode = p.stat().st_mode
    except FileNotFoundError:
        raise HAAuthError(f"file del token assente: {p}") from None
    if mode & 0o077:
        raise HAAuthError(f"permessi del file del token troppo larghi ({oct(mode & 0o777)}): "
                          "servono 600")
    token = p.read_text(encoding="utf-8").strip()
    if not token:
        raise HAAuthError("file del token vuoto")
    return token


def _default_ws_connect(url: str, *, open_timeout: float, max_size: int):
    from websockets.sync.client import connect
    return connect(url, open_timeout=open_timeout, close_timeout=5, max_size=max_size)


class HAClient:
    def __init__(self, config: HAConfig = HAConfig(), *, clock: Clock = SYSTEM_CLOCK,
                 sleep: Callable[[float], None] = _time.sleep,
                 urlopen: Callable[..., Any] = urllib.request.urlopen,
                 ws_connect: Callable[..., Any] = _default_ws_connect):
        self.config = config
        self._clock = clock
        self._sleep = sleep
        self._urlopen = urlopen
        self._ws_connect = ws_connect
        self.__token: str | None = None
        self._failures = 0
        self._open_until = 0.0
        self.stats = {"requests": 0, "retries": 0, "failures": 0, "breaker_trips": 0}

    def __repr__(self) -> str:
        return f"HAClient(base_url={self.config.base_url!r}, sola_lettura=True)"

    def _token(self) -> str:
        if self.__token is None:
            self.__token = read_token(self.config.token_file)
        return self.__token

    # ---------------------------------------------------------- interruttore

    @property
    def breaker_open(self) -> bool:
        return self._clock.time() < self._open_until

    def _guarded(self, what: str, fn: Callable[[], Any]) -> Any:
        if self.breaker_open:
            raise HAUnavailable(f"{what}: HA non raggiungibile di recente, interruttore aperto")
        attempt = 0
        while True:
            self.stats["requests"] += 1
            try:
                result = fn()
            except HAUnavailable as exc:
                self._failures += 1
                self.stats["failures"] += 1
                if self._failures >= self.config.breaker_threshold:
                    self._open_until = self._clock.time() + self.config.breaker_cooldown_s
                    self.stats["breaker_trips"] += 1
                    raise HAUnavailable(f"{what}: {exc}; interruttore aperto") from None
                if attempt >= self.config.retries:
                    raise
                delay = min(self.config.backoff_s * (2 ** attempt), self.config.backoff_max_s)
                attempt += 1
                self.stats["retries"] += 1
                self._sleep(delay)
                continue
            self._failures = 0
            return result

    # ------------------------------------------------------------------ REST

    def rest_get(self, path: str, params: dict[str, str] | None = None) -> Any:
        if not rest_path_allowed(path):
            raise ReadOnlyViolation(f"percorso REST non ammesso: {path}")
        query = ("?" + urllib.parse.urlencode(params)) if params else ""
        url = self.config.base_url.rstrip("/") + path + query

        def call():
            req = urllib.request.Request(url, method="GET", headers={
                "Authorization": "Bearer " + self._token(), "Accept": "application/json"})
            try:
                with self._urlopen(req, timeout=self.config.timeout_s) as resp:
                    body = resp.read()
            except urllib.error.HTTPError as exc:
                code = exc.code
                if code in (401, 403):
                    raise HAAuthError(f"GET {path}: accesso negato ({code})") from None
                if code >= 500:
                    raise HAUnavailable(f"GET {path}: errore del server ({code})") from None
                raise HARequestError(f"GET {path}: richiesta rifiutata ({code})") from None
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                raise HAUnavailable(f"GET {path}: {type(exc).__name__}") from None
            try:
                return json.loads(body)
            except ValueError:
                raise HARequestError(f"GET {path}: risposta non JSON") from None

        return self._guarded(f"GET {path}", call)

    # ------------------------------------------------------------- websocket

    def ws(self, commands: list[dict]) -> list[Any]:
        """Esegue comandi di lettura su una sola connessione. Tutto o niente."""
        for cmd in commands:
            if cmd.get("type") not in WS_ALLOWED:
                raise ReadOnlyViolation(f"comando websocket non ammesso: {cmd.get('type')!r}")
            if "id" in cmd:
                raise ReadOnlyViolation("l'id dei comandi lo assegna il client")
        scheme = "wss" if self.config.base_url.startswith("https") else "ws"
        host = self.config.base_url.split("://", 1)[1].rstrip("/")
        url = f"{scheme}://{host}/api/websocket"

        def call():
            try:
                with self._ws_connect(url, open_timeout=self.config.timeout_s,
                                      max_size=self.config.ws_max_bytes) as conn:
                    return self._ws_session(conn, commands)
            except HAError:
                raise
            except Exception as exc:  # rete, timeout, handshake, connessione chiusa a meta'
                raise HAUnavailable(f"websocket interrotto: {type(exc).__name__}") from None

        return self._guarded("websocket", call)

    def _ws_session(self, conn, commands: list[dict]) -> list[Any]:
        t = self.config.timeout_s
        hello = json.loads(conn.recv(timeout=t))
        if hello.get("type") != "auth_required":
            raise HARequestError("websocket: saluto inatteso")
        conn.send(json.dumps({"type": "auth", "access_token": self._token()}))
        auth = json.loads(conn.recv(timeout=t))
        if auth.get("type") != "auth_ok":
            raise HAAuthError("websocket: token rifiutato")
        results = []
        for n, cmd in enumerate(commands, 1):
            conn.send(json.dumps({**cmd, "id": n}))
            while True:
                msg = json.loads(conn.recv(timeout=t))
                if msg.get("id") == n and msg.get("type") == "result":
                    break
            if not msg.get("success"):
                err = (msg.get("error") or {}).get("code", "errore")
                raise HARequestError(f"websocket {cmd['type']}: {err}")
            results.append(msg.get("result"))
        return results
