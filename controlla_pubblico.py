#!/usr/bin/env python3
"""Cerca dati personali in cio' che verrebbe pubblicato (git archive HEAD: senza cronologia ne' file esclusi).

    python3 controlla_pubblico.py [file-con-parole-private]

Il file delle parole private (una per riga) sta fuori dal repository. Esce con errore se trova qualcosa.
"""
import io, re, subprocess, sys, tarfile

GENERICI = {
    "indirizzo di rete": r"\b(?:192\.168|10\.\d{1,3})\.\d{1,3}\.\d{1,3}\b",
    "cartella personale": r"/(?:Users|home)/[a-z][\w-]+|/mnt/" + "nvme",
    "email": r"\b[\w.+-]+@[\w-]+\.(?:com|it|net|org|eu)\b",
    "MAC": r"(?i)\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b",
    "chiave ssh": r"ssh-ed25519 AAAA[A-Za-z0-9+/]{20,}",
    "numero di serie": r"_[a-z]+\d*v?\d{10,}_",
}
PERMESSI = {"LICENSE", "NOTICE"}          # qui il nome dell'autore e' voluto

parole = []
if len(sys.argv) > 1:
    with open(sys.argv[1], encoding="utf-8") as f:
        parole = [r.strip() for r in f if r.strip() and not r.startswith("#")]
regole = {n: re.compile(r) for n, r in GENERICI.items()}
if parole:
    regole["parola privata"] = re.compile(
        r"(?i)(?<![a-zà-ù])(?<!santo )(?:%s)(?![a-zà-ù])" % "|".join(map(re.escape, parole)))
trovati = letti = 0
dati = subprocess.run(["git", "archive", "HEAD"], stdout=subprocess.PIPE, check=True).stdout
for m in tarfile.open(fileobj=io.BytesIO(dati)):
    if not m.isfile() or m.name in PERMESSI:
        continue
    letti += 1
    testo = tarfile.open(fileobj=io.BytesIO(dati)).extractfile(m).read().decode("utf-8", "replace")
    for riga, contenuto in enumerate([m.name] + testo.splitlines()):
        for nome, rx in regole.items():
            if rx.search(contenuto):
                trovati += 1
                print("%s:%d  %s" % (m.name, riga, nome))
print("%d file controllati, %d segnalazioni" % (letti, trovati))
sys.exit(1 if trovati else 0)
