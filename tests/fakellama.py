"""llama-server finto per i test della F4: HTTP vero su 127.0.0.1, comportamento regolabile.

Riproduce le parti dell'API documentate nel README di llama-server che usiamo:
``/health`` (pubblico), ``/props``, ``/slots`` (``is_processing``), ``/metrics``
(``llamacpp:tokens_predicted_total``), ``/v1/chat/completions`` con e senza stream,
``usage`` e ``timings`` (``cache_n``, ``prompt_n``), ``reasoning_content``.
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


@dataclass
class Behaviour:
    key: str | None = "chiave-di-prova-123"
    honor_max_tokens: bool = True
    grammar: str = "ok"                 # ok | broken_once | broken
    reasoning: str = "separate"         # separate | think_tag | none
    slots: int = 2
    stop_on_disconnect: bool = True
    cache: bool = True
    token_delay: float = 0.004
    nondeterministic: bool = False
    status_override: int | None = None
    tools_native: bool = True           # emette tool_calls quando la richiesta porta 'tools'


class FakeLlama:
    def __init__(self, behaviour: Behaviour | None = None):
        self.b = behaviour or Behaviour()
        self.lock = threading.Lock()
        self.busy = [False] * self.b.slots
        self.slot_free = threading.Condition(self.lock)
        self.tokens_total = 0
        self.requests: list[dict] = []
        self.seen_prefixes: set[str] = set()
        self.json_calls = 0
        self.counter = 0
        fake = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _send(self, code, obj, ctype="application/json"):
                data = (json.dumps(obj) if ctype == "application/json" else obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _authorized(self):
                if fake.b.key is None:
                    return True
                return self.headers.get("Authorization") == f"Bearer {fake.b.key}"

            def do_GET(self):
                path = self.path.split("?")[0]
                if path == "/health":
                    return self._send(200, {"status": "ok"})
                if not self._authorized():
                    return self._send(401, {"error": {"message": "Invalid API Key"}})
                if path == "/props":
                    return self._send(200, {"build_info": "b9999-finto", "total_slots": fake.b.slots})
                if path == "/slots":
                    with fake.lock:
                        return self._send(200, [{"id": i, "is_processing": b}
                                                for i, b in enumerate(fake.busy)])
                if path == "/metrics":
                    with fake.lock:
                        n = fake.tokens_total
                    return self._send(200, "# HELP llamacpp:tokens_predicted_total x\n"
                                      f"llamacpp:tokens_predicted_total {n}\n"
                                      "llamacpp:requests_processing 0\n", "text/plain")
                return self._send(404, {"error": "not found"})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                if not self._authorized():
                    return self._send(401, {"error": {"message": "Invalid API Key"}})
                if self.path != "/v1/chat/completions":
                    return self._send(404, {"error": "not found"})
                if fake.b.status_override:
                    return self._send(fake.b.status_override, {"error": "guasto"})
                fake.requests.append(body)
                slot = fake._acquire()
                try:
                    if body.get("stream"):
                        self._stream(body)
                    else:
                        self._send(200, fake._complete(body))
                finally:
                    fake._release(slot)

            def _stream(self, body):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                counter = [0]
                try:
                    self._generate(fake._limit(body, 400), counter)
                finally:
                    # come llama-server (verificato su b13521): il contatore si aggiorna
                    # solo a fine richiesta
                    with fake.lock:
                        fake.tokens_total += counter[0]

            def _generate(self, limit, counter):
                alive = True
                for i in range(limit):
                    time.sleep(fake.b.token_delay)
                    counter[0] += 1
                    if not alive:
                        continue
                    ev = {"choices": [{"index": 0, "delta": {"content": f"parola{i} "},
                                       "finish_reason": None}]}
                    try:
                        self._chunk(f"data: {json.dumps(ev)}\n\n")
                    except OSError:
                        alive = False
                        if fake.b.stop_on_disconnect:
                            return
                if alive:
                    try:
                        end = {"choices": [{"index": 0, "delta": {}, "finish_reason": "length"}]}
                        self._chunk(f"data: {json.dumps(end)}\n\ndata: [DONE]\n\n")
                        self._chunk("")
                    except OSError:
                        pass

            def _chunk(self, text):
                data = text.encode()
                self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
                self.wfile.flush()

        class Server(ThreadingHTTPServer):
            def handle_error(self, request, client_address):
                pass                              # client che chiude a meta': voluto

        self.server = Server(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()

    # ----------------------------------------------------------------- logica

    def _acquire(self) -> int:
        with self.slot_free:
            while all(self.busy):
                self.slot_free.wait()
            i = self.busy.index(False)
            self.busy[i] = True
            return i

    def _release(self, i: int) -> None:
        with self.slot_free:
            self.busy[i] = False
            self.slot_free.notify_all()

    def _limit(self, body, natural):
        mt = int(body.get("max_tokens") or natural)
        return min(natural, mt) if self.b.honor_max_tokens else natural

    def _complete(self, body) -> dict:
        msgs = body["messages"]
        user = msgs[-1]["content"]
        system = msgs[0]["content"] if msgs[0]["role"] == "system" else ""
        if body.get("tools") and self.b.tools_native:
            call = {"id": "call_1", "type": "function",
                    "function": {"name": "leggi_storico_temperatura",
                                 "arguments": '{"stanza": "cucina", "giorni": 3}'}}
            msg = {"role": "assistant", "content": None, "tool_calls": [call]}
            prompt_n = sum(len(m["content"].split()) for m in msgs if m.get("content"))
            return {"choices": [{"index": 0, "message": msg, "finish_reason": "tool_calls"}],
                    "usage": {"prompt_tokens": prompt_n, "completion_tokens": 5,
                              "total_tokens": prompt_n + 5},
                    "timings": {"cache_n": 0, "prompt_n": prompt_n}}
        if body.get("response_format"):
            self.json_calls += 1
            good = '{"stanza": "cucina", "gradi": 21}'
            bad = '{"stanza": "cucina", "gradi": "ventuno"'
            if self.b.grammar == "broken" or (self.b.grammar == "broken_once" and self.json_calls == 1):
                words = bad.split(" ")
            else:
                words = good.split(" ")
            natural = len(words)
        elif "cento" in user or "racconto" in user:
            words = [f"città{i}" for i in range(100)]
            natural = 100
        else:
            words = ["pronto", "5"] if "2+3" not in user else ["5"]
            natural = len(words)
        if self.b.nondeterministic and not body.get("response_format"):
            self.counter += 1
            words = words + [f"x{self.counter}"]
            natural += 1
        n = self._limit(body, natural)
        text = " ".join(words[:n])
        time.sleep(self.b.token_delay * n)
        with self.lock:
            self.tokens_total += n
        msg: dict = {"role": "assistant", "content": text}
        if self.b.reasoning == "separate":
            msg["reasoning_content"] = "penso alla risposta"
        elif self.b.reasoning == "think_tag":
            msg["content"] = "<think>penso alla risposta</think>\n" + text
        prompt_n = sum(len(m["content"].split()) for m in msgs)
        cache_n = 0
        if self.b.cache and body.get("cache_prompt", True) and system in self.seen_prefixes:
            cache_n = len(system.split())
        self.seen_prefixes.add(system)
        return {"choices": [{"index": 0, "message": msg,
                             "finish_reason": "length" if n < natural else "stop"}],
                "usage": {"prompt_tokens": prompt_n, "completion_tokens": n,
                          "total_tokens": prompt_n + n},
                "timings": {"cache_n": cache_n, "prompt_n": prompt_n - cache_n}}
