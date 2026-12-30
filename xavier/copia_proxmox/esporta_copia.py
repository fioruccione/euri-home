#!/usr/bin/env python3
"""Scrive su stdout un tar.gz con una copia coerente dell'archivio di Euri.

Gira sullo Xavier, avviato dal Proxmox con una chiave che permette solo questo.
Apre l'archivio in sola lettura (WAL compreso) e non lascia file permanenti.
"""
import hashlib, os, shutil, sqlite3, sys, tarfile, tempfile

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATI = BASE + "/euri-home/dati"
PROFILI = BASE + "/euri_webapp/service/profiles.test.json"


def main():
    os.umask(0o077)
    tmp = tempfile.mkdtemp(prefix="copia-euri-", dir=BASE)
    try:
        src = sqlite3.connect("file:%s/home.db?mode=ro" % DATI, uri=True, timeout=30)
        dst = sqlite3.connect(tmp + "/home.db")
        src.backup(dst)
        src.close()
        # un file solo, apribile anche senza -wal e -shm
        dst.execute("PRAGMA journal_mode=DELETE")
        esito = dst.execute("PRAGMA integrity_check").fetchone()[0]
        dst.close()
        if esito != "ok":
            sys.exit("integrita' della copia non ok: %s" % esito)
        if os.path.exists(DATI + "/home.erasure.jsonl"):     # nasce con la prima cancellazione
            shutil.copy2(DATI + "/home.erasure.jsonl", tmp)
        shutil.copy2(PROFILI, tmp)
        if os.path.isdir(DATI + "/resoconti"):               # nasce con la prima acquisizione
            shutil.copytree(DATI + "/resoconti", tmp + "/resoconti")
        for f in ("casa.json", "sensors.yaml", "schede.json"):          # la casa vera non sta nel git
            if os.path.exists(BASE + "/euri-home/config/" + f):
                shutil.copy2(BASE + "/euri-home/config/" + f, tmp)
        cfg = BASE + "/euri-home/config/configura"       # configurazione approvata: per nome, cosi' il token di Home Assistant resta fuori
        for f in ("casa_configurata.json", "carta_della_casa.md", "bozza.json", "trovati.json"):
            if os.path.exists(cfg + "/" + f):
                os.makedirs(tmp + "/configura", exist_ok=True)
                shutil.copy2(cfg + "/" + f, tmp + "/configura")
        righe = []
        for d, _, ff in os.walk(tmp):
            for f in ff:
                p = os.path.join(d, f)
                with open(p, "rb") as h:
                    righe.append("%s  %s\n" % (hashlib.sha256(h.read()).hexdigest(),
                                                os.path.relpath(p, tmp)))
        with open(tmp + "/SHA256SUMS", "w") as h:
            h.writelines(sorted(righe))
        with tarfile.open(fileobj=sys.stdout.buffer, mode="w|gz") as t:
            t.add(tmp, arcname="euri")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


main()
