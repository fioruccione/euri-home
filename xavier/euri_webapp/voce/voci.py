#!/usr/bin/env python3
"""Riconoscitore e sintesi, ciascuno nel suo processo e solo su 127.0.0.1: voci.py ascolto|parola PORTA CARTELLA_MODELLI THREAD
L'audio resta in memoria; nei registri vanno solo durate. Le due versioni di sherpa-onnx sono diverse: ognuno parte col suo PYTHONPATH."""
import io, json, re, sys, threading, time, wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import numpy as np, sherpa_onnx as sh
CHE, PORTA, MODELLI, N = sys.argv[1], int(sys.argv[2]), Path(sys.argv[3]), int(sys.argv[4])
UNO = threading.Lock()


def trova(cartella, nome):
    f = [x for x in (MODELLI / cartella).rglob(nome) if not x.name.startswith("._")]
    if len(f) != 1: raise SystemExit("%s/%s: %d file" % (cartella, nome, len(f)))
    return str(f[0])


def senza_silenzi(x, sr):
    """Toglie il silenzio prima e dopo: la soglia segue il rumore di fondo della registrazione."""
    p = sr // 50; e = np.sqrt((x[:len(x) // p * p].reshape(-1, p) ** 2).mean(1) + 1e-12)
    if not len(e) or e.max() < .004: return x[:0]
    v = np.flatnonzero(e > max(.003, min(np.percentile(e, 10) * 3, e.max() * .15)))
    return x[max(0, v[0] - 12) * p:(v[-1] + 13) * p] if len(v) else x[:0]


if CHE == "ascolto":
    R = sh.OfflineRecognizer.from_transducer(encoder=trova("parakeet", "encoder.int8.onnx"), decoder=trova("parakeet", "decoder.int8.onnx"), joiner=trova("parakeet", "joiner.int8.onnx"), tokens=trova("parakeet", "tokens.txt"), num_threads=N, model_type="nemo_transducer", provider="cpu")

    def fai(corpo):
        with wave.open(io.BytesIO(corpo)) as w:
            if (w.getnchannels(), w.getsampwidth(), w.getframerate()) != (1, 2, 16000): raise ValueError("formato")
            x = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype("float32") / 32768
        x = senza_silenzi(x, 16000)
        if len(x) < 4000: return dict(testo="")
        s = R.create_stream(); s.accept_waveform(16000, x); R.decode_stream(s)
        return dict(testo=re.sub(r"<unk>\s*C?\b", " gradi", s.result.text).strip())
else:
    m = trova("paola", "*.onnx"); c = Path(m + ".json"); k = dict(length_scale=1., noise_scale=.667, noise_scale_w=.8)
    if c.exists(): v = json.loads(c.read_text()).get("inference", {}); k = dict(length_scale=float(v.get("length_scale", 1)), noise_scale=float(v.get("noise_scale", .667)), noise_scale_w=float(v.get("noise_w", .8)))
    d = [str(x) for x in (MODELLI / "paola").rglob("espeak-ng-data") if x.is_dir()][0]
    T = sh.OfflineTts(sh.OfflineTtsConfig(model=sh.OfflineTtsModelConfig(vits=sh.OfflineTtsVitsModelConfig(model=m, tokens=trova("paola", "tokens.txt"), data_dir=d, lexicon="", **k), num_threads=N, provider="cpu"), max_num_sentences=1))

    def fai(corpo):
        a = T.generate(json.loads(corpo.decode("utf-8"))["testo"][:1200], sid=0, speed=1.0); x = np.asarray(a.samples, dtype=np.float32)
        if not len(x) or not np.isfinite(x).all(): raise ValueError("audio vuoto")
        b = io.BytesIO()
        with wave.open(b, "wb") as w: w.setparams((1, 2, int(a.sample_rate), 0, "NONE", "")); w.writeframes((x / max(np.abs(x).max(), 1e-6) * .9 * 32767).astype("<i2").tobytes())
        return b.getvalue()


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"; timeout = 30
    def log_message(self, *a): pass
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not 0 < n < 2_000_000: self.close_connection = True; self.send_error(413); return
        corpo = self.rfile.read(n); t = time.monotonic()
        try:
            with UNO: r = fai(corpo)
            s, b, tipo = (200, r, "audio/wav") if isinstance(r, bytes) else (200, json.dumps(r).encode(), "application/json")
        except Exception as e: s, b, tipo = 500, type(e).__name__.encode(), "text/plain"
        sys.stderr.write("[voci] %s %d in %.2f s\n" % (CHE, s, time.monotonic() - t)); sys.stderr.flush()
        self.send_response(s); self.send_header("Content-Type", tipo); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)


sys.stderr.write("[voci] %s pronto\n" % CHE); sys.stderr.flush(); ThreadingHTTPServer(("127.0.0.1", PORTA), H).serve_forever()
