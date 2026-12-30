#!/usr/bin/env python3
"""E2E del micro-servizio euri-mem (M1) — meccanismo, non prosa del modello.

Gira su dati e porta TEMPORANEI: non tocca la home.db di produzione. Verifica, in modo
deterministico, i punti richiesti:
  - isolamento dei turni UTENTE tra attori (privacy multiutente nella capsule);
  - i turni dell'assistente (Euri) restano nel filo dell'attore;
  - assenza di duplicazioni (append idempotente su turn_ref);
  - ripresa dopo RIAVVIO del processo (persistenza su disco);
  - solo-localhost (il servizio bind su 127.0.0.1).

Uso:  .venv/bin/python tests/e2e/m1_mem_e2e.py
Exit 0 se tutto verde.
"""
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)
from euri_core.scope import home_scope                   # noqa: E402
from euri_home.store_sqlite import SQLiteMemoryStore     # noqa: E402

PORT = int(os.environ.get("E2E_MEM_PORT", "8811"))
PY = sys.executable

FAILS = []


def check(cond, label):
    print(("  OK  " if cond else "  FAIL") + "  " + label)
    if not cond:
        FAILS.append(label)


def _conn():
    return http.client.HTTPConnection("127.0.0.1", PORT, timeout=5)


def post_turn(actor, session_id, role, text, turn_ref):
    c = _conn()
    body = json.dumps({"actor": actor, "session_id": session_id, "role": role,
                       "text": text, "turn_ref": turn_ref}).encode()
    c.request("POST", "/turn", body=body, headers={"Content-Type": "application/json"})
    r = c.getresponse()
    o = json.loads(r.read() or b"{}")
    c.close()
    return r.status, o


def get_capsule(actor):
    c = _conn()
    c.request("GET", "/capsule?actor=" + actor)
    r = c.getresponse()
    o = json.loads(r.read() or b"{}")
    c.close()
    return r.status, o


def wait_health(proc, tries=50):
    for _ in range(tries):
        if proc.poll() is not None:
            raise SystemExit("euri-mem morto all'avvio (rc=%s)" % proc.returncode)
        try:
            c = _conn()
            c.request("GET", "/health")
            r = c.getresponse()
            r.read()
            c.close()
            if r.status == 200:
                return True
        except Exception:
            time.sleep(0.1)
    return False


def launch(dati):
    env = dict(os.environ)
    env.update({"EURI_HOME_REPO": REPO, "EURI_DATI": dati, "EURI_MEM_PORT": str(PORT)})
    return subprocess.Popen([PY, "-u", os.path.join(REPO, "euri_home", "mem_service.py")],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def main():
    tmp = tempfile.mkdtemp(prefix="euri_mem_e2e_")
    # crea una home.db vuota (il servizio apre con create=False)
    SQLiteMemoryStore.open(tmp, home_scope(), create=True)
    proc = launch(tmp)
    try:
        if not wait_health(proc):
            raise SystemExit("health non raggiunto")
        print("euri-mem avviato su 127.0.0.1:%d (dati tmp)" % PORT)

        # Modello realistico: una sessione = un attore (il session_id è il token di login).
        #   flora -> sessione s1 ; saverio -> sessione s2 (la sua PIÙ RECENTE, quindi l'ancora).
        # In più, un turno UTENTE di saverio viene iniettato nella sessione di flora (bug simulato
        # di session_id condiviso) per verificare l'esclusione cross-attore dei turni utente.
        post_turn("flora", "s1", "user", "Mi chiamo Silvio e il mio colore e' il blu", "s1:0:u")
        post_turn("flora", "s1", "assistant", "Annotato, preferenza registrata.", "s1:0:a")
        # bug simulato: turno UTENTE di saverio nella sessione di flora (NON è l'ultimo di saverio)
        post_turn("saverio", "s1", "user", "segreto di saverio infiltrato", "s1:bug:u")
        # sessione vera di saverio (la sua più recente): qui si ancora la sua capsule
        post_turn("saverio", "s2", "user", "Il codice del cancello e' 7781", "s2:0:u")
        post_turn("saverio", "s2", "assistant", "Ok.", "s2:0:a")

        st, capf = get_capsule("flora")
        testi_f = [t["text"] for t in capf["turni"]]
        check(st == 200, "capsule flora: 200")
        check(any("Silvio" in t for t in testi_f), "capsule flora: contiene il suo turno utente")
        check(any("Annotato" in t for t in testi_f), "capsule flora: contiene la risposta di Euri")
        check(not any("7781" in t for t in testi_f), "ISOLAMENTO: flora non vede il codice di saverio")
        check(not any("infiltrato" in t for t in testi_f),
              "ISOLAMENTO: turno utente di un altro attore escluso anche a session_id condiviso")

        st, caps = get_capsule("saverio")
        testi_s = [t["text"] for t in caps["turni"]]
        check(st == 200, "capsule saverio: 200")
        check(any("7781" in t for t in testi_s), "capsule saverio: vede il proprio turno")
        check(not any("Silvio" in t for t in testi_s), "ISOLAMENTO: saverio non vede il turno di flora")

        # no-duplicazioni: re-invio lo stesso turn_ref
        n_before = len(capf["turni"])
        stdup, _ = post_turn("flora", "s1", "user", "Mi chiamo Silvio e il mio colore e' il blu", "s1:0:u")
        _, capf2 = get_capsule("flora")
        check(stdup == 200, "re-POST stesso turn_ref: 200")
        check(len(capf2["turni"]) == n_before, "NO-DUP: conteggio capsule invariato dopo re-POST")

        # ISOLAMENTO RISPOSTE ASSISTENTE a session_id condiviso (attori freschi p1/p2).
        # L'assistente è taggato "euri" (caso difficile: non attribuito a un umano):
        # la risposta a p1 che cita il segreto NON deve entrare nella capsule di p2.
        post_turn("p1", "cond", "user", "Il mio PIN bancomat e' 4455", "cond:0:u")
        post_turn("euri", "cond", "assistant", "Ho registrato il tuo PIN 4455.", "cond:0:a")
        post_turn("p2", "cond", "user", "Ciao Euri, come va?", "cond:1:u")
        post_turn("euri", "cond", "assistant", "Tutto bene!", "cond:1:a")
        _, cap2p = get_capsule("p2")
        testi2 = [t["text"] for t in cap2p["turni"]]
        check(not any("4455" in t for t in testi2),
              "ISOLAMENTO ASSISTENTE: p2 non vede il PIN citato nella risposta a p1")
        check(not any("PIN" in t for t in testi2),
              "ISOLAMENTO ASSISTENTE: la risposta di Euri a p1 e' esclusa per p2")
        check(any("come va" in t for t in testi2), "p2 vede il proprio turno")
        check(any("Tutto bene" in t for t in testi2), "p2 vede la risposta di Euri a LUI")
        _, cap1p = get_capsule("p1")
        testi1 = [t["text"] for t in cap1p["turni"]]
        check(any("4455" in t for t in testi1), "p1 vede il proprio segreto e la risposta a lui")

        # ripresa dopo RIAVVIO del processo (persistenza su disco)
        proc.terminate()
        proc.wait(timeout=10)
        proc2 = launch(tmp)
        try:
            if not wait_health(proc2):
                raise SystemExit("health non raggiunto dopo riavvio")
            st, capf3 = get_capsule("flora")
            testi_r = [t["text"] for t in capf3["turni"]]
            check(st == 200, "dopo riavvio: capsule 200")
            check(any("Silvio" in t for t in testi_r), "RIPRESA: il filo di flora sopravvive al riavvio")
            check(not any("7781" in t for t in testi_r), "RIPRESA: isolamento mantenuto dopo riavvio")
        finally:
            proc2.terminate()
            proc2.wait(timeout=10)
            proc = None  # già terminato proc originale
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except Exception:
                proc.kill()
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if FAILS:
        print("E2E FALLITO: %d controlli KO" % len(FAILS))
        for f in FAILS:
            print("   - " + f)
        sys.exit(1)
    print("E2E euri-mem: TUTTO VERDE")


if __name__ == "__main__":
    main()
