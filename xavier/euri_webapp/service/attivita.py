"""Che cosa sta facendo il Xavier: legge numeri che esistono gia' (posti del motore, /sys, /proc), senza usare il modello.
Non dice mai chi scrive o che cosa. Una lettura al secondo al massimo, qualunque sia il numero di pagine aperte."""
import glob, http.client, json, threading, time

CARICO_GPU = "/sys/devices/gpu.0/load"
ZONE = "/sys/class/thermal/thermal_zone*"
MEMORIA = "/proc/meminfo"


def _testo(p):
    try:
        with open(p) as f: return f.read().strip()
    except OSError:
        return ""


def macchina(pausa=0.02):
    """Uso della GPU (media di cinque letture vicine), temperatura piu' alta, memoria libera. Quello che non si legge manca."""
    r, v = {}, []
    for i in range(5):
        x = _testo(CARICO_GPU)
        if not x.isdigit(): break
        v.append(int(x) / 10); time.sleep(pausa)
    if v: r["gpu"] = round(sum(v) / len(v))
    t = [int(_testo(z + "/temp")) / 1000 for z in glob.glob(ZONE) if _testo(z + "/type") != "PMIC-Die" and _testo(z + "/temp").isdigit()]
    if t: r["gradi"] = round(max(t))
    m = dict(l.split(":", 1) for l in _testo(MEMORIA).splitlines() if ":" in l)
    try:
        r["memoria_libera"], r["memoria"] = (round(int(m[k].split()[0]) / 1048576, 1) for k in ("MemAvailable", "MemTotal"))
    except (KeyError, ValueError, IndexError):
        pass
    return r


def riassumi(posti, prima, passati):
    """Dai posti del motore: legge (con la percentuale) o scrive (con la velocita', dal confronto con la lettura precedente)."""
    if not posti: raise ValueError("nessun posto")            # un elenco vuoto non vuol dire libero
    r, ora, perc, vel = {"fase": "libero", "lavori": 0, "posti": len(posti)}, {}, [], []
    for p in posti:
        if not p.get("is_processing"): continue
        r["lavori"] += 1
        scritti = ((p.get("next_token") or [{}])[0] or {}).get("n_decoded") or 0
        if not scritti:
            tot = p.get("n_prompt_tokens") or 0
            tot -= p.get("n_prompt_tokens_cache") or 0        # quello gia' in memoria non e' lavoro da fare
            if tot > 0: perc.append(min(99, 100 * (p.get("n_prompt_tokens_processed") or 0) // tot))
            continue
        k = (p.get("id"), p.get("id_task")); ora[k] = scritti
        if k in prima and passati > 0 and scritti > prima[k]: vel.append((scritti - prima[k]) / passati)
    if ora: r["fase"] = "scrive"
    elif r["lavori"]: r["fase"] = "legge"
    if perc: r["letto"] = min(perc)
    if vel: r["velocita"] = round(sum(vel), 1)
    return r, ora


class Attivita:
    def __init__(self, motore, ogni=1.0, orologio=time.monotonic):
        self.motore, self.ogni, self.orologio = motore, ogni, orologio
        self.lock, self.quando, self.esito, self.prima = threading.Lock(), None, None, {}

    def _get(self, path):
        c = http.client.HTTPConnection(self.motore.hostname, self.motore.port or 80, timeout=4)
        try:
            c.request("GET", path); return json.loads(c.getresponse().read() or b"null")
        finally:
            c.close()

    def _leggi(self):
        try:
            if not (self._get("/health") or {}).get("ready"):
                self.prima = {}; return {"state": "errore", "fase": "errore", "detail": "il modello si sta avviando"}
        except (OSError, ValueError, AttributeError, http.client.HTTPException):
            self.prima = {}; return {"state": "errore", "fase": "errore", "detail": "il modello non risponde"}
        t = self.orologio()
        try:
            r, self.prima = riassumi(self._get("/slots"), self.prima, t - self.quando if self.quando is not None else 0)
        except (OSError, ValueError, TypeError, AttributeError, http.client.HTTPException):
            self.prima = {}; r = {"fase": "ignoto"}       # il modello c'e', ma che cosa fa non si sa: non si dice "libero"
        self.quando = t
        r["state"] = {"libero": "disponibile", "ignoto": "non noto"}.get(r["fase"], "occupato")     # parole di prima, per le pagine gia' aperte
        r["detail"] = {"libero": "pronto", "ignoto": "attivita' non leggibile"}.get(r["fase"], "sta elaborando")
        return r

    def stato(self):
        # chi arriva mentre un altro legge prende l'ultimo esito, se c'e'
        if not self.lock.acquire(blocking=self.esito is None): return self.esito
        try:
            if self.esito is None or self.orologio() - self._fatto >= self.ogni:
                self.esito = dict(self._leggi(), **macchina()); self._fatto = self.orologio()
            return self.esito
        finally:
            self.lock.release()
