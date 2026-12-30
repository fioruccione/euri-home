"""Client HA: sola lettura per costruzione, interruzioni, token mai esposto (F3)."""
from __future__ import annotations

import http.server
import io
import json
import os
import threading
import urllib.error

import pytest

from euri_core.ports import FrozenClock
from euri_home.ha.client import (
    HAAuthError, HAClient, HAConfig, HARequestError, HAUnavailable, ReadOnlyViolation,
    read_token, rest_path_allowed,
)

TOKEN = "TOKEN-DI-PROVA-segretissimo-42"


@pytest.fixture
def token_file(tmp_path):
    p = tmp_path / "token"
    p.write_text(TOKEN + "\n")
    os.chmod(p, 0o600)
    return str(p)


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def make_client(token_file, behaviours, **cfg):
    """``behaviours``: lista di risposte o eccezioni, una per tentativo."""
    calls, sleeps = [], []

    def urlopen(req, timeout):
        calls.append(req)
        b = behaviours[min(len(calls) - 1, len(behaviours) - 1)]
        if isinstance(b, BaseException):
            raise b
        return FakeResp(json.dumps(b).encode())
    clock = FrozenClock(1000.0, step=0.0)
    c = HAClient(HAConfig(base_url="http://ha.test", token_file=token_file, **cfg), clock=clock,
                 sleep=sleeps.append, urlopen=urlopen)
    return c, calls, sleeps, clock


def http_error(code):
    return urllib.error.HTTPError("http://ha.test/api/states", code, "x", {}, None)


@pytest.mark.parametrize("path,ok", [
    ("/api/", True), ("/api/states", True), ("/api/states/sensor.x", True),
    ("/api/history/period/2026-12-16T00:00:00Z", True), ("/api/logbook", True),
    ("/api/services/climate/set_temperature", False), ("/api/config/core/check_config", False),
    ("/api/config", True),
    ("/api/events/x", False), ("/api/template", False), ("/api/states/../services", False),
    ("/api/statesx", False), ("/auth/token", False), ("/api/states?x=1", False),
])
def test_rest_paths(path, ok):
    assert rest_path_allowed(path) is ok


def test_disallowed_path_never_reaches_the_network(token_file):
    c, calls, _, _ = make_client(token_file, [{}])
    with pytest.raises(ReadOnlyViolation):
        c.rest_get("/api/services/switch/turn_off")
    assert calls == []


def test_only_get_is_ever_sent(token_file):
    c, calls, _, _ = make_client(token_file, [[{"entity_id": "sensor.x"}]])
    assert c.rest_get("/api/states") == [{"entity_id": "sensor.x"}]
    assert calls[0].get_method() == "GET" and calls[0].data is None


@pytest.mark.parametrize("cmd", ["call_service", "fire_event", "config/entity_registry/update",
                                 "execute_script", "subscribe_trigger", "auth/long_lived_access_token"])
def test_disallowed_ws_commands_never_connect(token_file, cmd):
    connects = []
    c = HAClient(HAConfig(token_file=token_file), ws_connect=lambda *a, **k: connects.append(1))
    with pytest.raises(ReadOnlyViolation):
        c.ws([{"type": "get_states"}, {"type": cmd}])
    assert connects == []


def test_retry_with_growing_backoff_then_give_up(token_file):
    c, calls, sleeps, _ = make_client(token_file, [http_error(503)], retries=3)
    with pytest.raises(HAUnavailable):
        c.rest_get("/api/states")
    assert len(calls) == 4 and sleeps == [2.0, 4.0, 8.0]


def test_transient_failure_recovers(token_file):
    c, calls, _, _ = make_client(token_file, [urllib.error.URLError("rete giu'"), TimeoutError(),
                                              {"message": "API running."}])
    assert c.rest_get("/api/") == {"message": "API running."}
    assert c.stats["retries"] == 2


@pytest.mark.parametrize("err,exc", [(http_error(401), HAAuthError), (http_error(403), HAAuthError),
                                     (http_error(404), HARequestError)])
def test_no_retry_on_auth_or_request_errors(token_file, err, exc):
    c, calls, sleeps, _ = make_client(token_file, [err])
    with pytest.raises(exc):
        c.rest_get("/api/states")
    assert len(calls) == 1 and sleeps == []


def test_breaker_opens_fails_fast_and_recovers(token_file):
    c, calls, _, clock = make_client(token_file, [ConnectionResetError()], retries=0,
                                     breaker_threshold=3, breaker_cooldown_s=60)
    for _ in range(3):
        with pytest.raises(HAUnavailable):
            c.rest_get("/api/states")
    assert c.breaker_open and len(calls) == 3
    with pytest.raises(HAUnavailable, match="interruttore"):
        c.rest_get("/api/states")
    assert len(calls) == 3                                 # niente rete a interruttore aperto
    clock.t += 61
    assert not c.breaker_open


def test_non_json_answer_is_a_request_error(token_file):
    c, _, _, _ = make_client(token_file, [{}])
    c._urlopen = lambda req, timeout: FakeResp(b"<html>")
    with pytest.raises(HARequestError):
        c.rest_get("/api/states")


def test_token_file_permissions(tmp_path):
    p = tmp_path / "t"
    p.write_text("x")
    os.chmod(p, 0o644)
    with pytest.raises(HAAuthError, match="600"):
        read_token(str(p))
    with pytest.raises(HAAuthError):
        read_token(str(tmp_path / "manca"))


def test_token_never_appears_in_errors_or_repr(token_file):
    messages = []
    for err in (http_error(401), http_error(500), urllib.error.URLError("x"), http_error(400)):
        c, _, _, _ = make_client(token_file, [err], retries=0)
        try:
            c.rest_get("/api/states")
        except Exception as exc:
            messages += [str(exc), repr(exc), repr(c)]
    assert messages and all(TOKEN not in m for m in messages)


# ------------------------------------------------------------- server veri locali


class Handler(http.server.BaseHTTPRequestHandler):
    seen: list = []

    def do_GET(self):
        Handler.seen.append((self.command, self.path, self.headers.get("Authorization")))
        body = json.dumps([{"entity_id": "sensor.x", "state": "1"}]).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def test_real_http_roundtrip(token_file):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        c = HAClient(HAConfig(base_url=f"http://127.0.0.1:{srv.server_port}",
                              token_file=token_file, timeout_s=5))
        assert c.rest_get("/api/states")[0]["entity_id"] == "sensor.x"
        assert Handler.seen[-1] == ("GET", "/api/states", "Bearer " + TOKEN)
    finally:
        srv.shutdown()


def test_real_http_server_down(token_file):
    c = HAClient(HAConfig(base_url="http://127.0.0.1:9", token_file=token_file, timeout_s=1,
                          retries=1), sleep=lambda s: None)
    with pytest.raises(HAUnavailable):
        c.rest_get("/api/states")


def _ws_server(behaviour):
    from websockets.sync.server import serve

    def handler(ws):
        ws.send(json.dumps({"type": "auth_required"}))
        auth = json.loads(ws.recv())
        if auth.get("access_token") != TOKEN or behaviour == "bad_auth":
            ws.send(json.dumps({"type": "auth_invalid"}))
            return
        ws.send(json.dumps({"type": "auth_ok"}))
        for _ in range(10):
            msg = json.loads(ws.recv())
            if behaviour == "drop":
                return                                     # connessione chiusa a meta'
            ws.send(json.dumps({"type": "event", "id": 999}))   # rumore da ignorare
            ws.send(json.dumps({"id": msg["id"], "type": "result", "success": True,
                                "result": {"eco": msg["type"]}}))
    srv = serve(handler, "127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@pytest.mark.parametrize("behaviour,exc", [("ok", None), ("drop", HAUnavailable),
                                           ("bad_auth", HAAuthError)])
def test_real_websocket(token_file, behaviour, exc):
    srv = _ws_server(behaviour)
    port = srv.socket.getsockname()[1]
    try:
        c = HAClient(HAConfig(base_url=f"http://127.0.0.1:{port}", token_file=token_file,
                              timeout_s=5, retries=1), sleep=lambda s: None)
        cmds = [{"type": "get_states"}, {"type": "get_config"}]
        if exc is None:
            assert c.ws(cmds) == [{"eco": "get_states"}, {"eco": "get_config"}]
        else:
            with pytest.raises(exc):
                c.ws(cmds)
            if exc is HAAuthError:
                assert c.stats["requests"] == 1            # nessun nuovo tentativo
    finally:
        srv.shutdown()
