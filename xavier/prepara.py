#!/usr/bin/env python3
"""Compila i modelli di xavier/ (servizi, copia sul Proxmox) con i valori della propria installazione.

    python3 xavier/prepara.py config/installazione.json cartella-di-uscita

Copiare config/installazione.esempio.json in config/installazione.json (non va in git). I file prodotti
possono contenere l'indirizzo segreto del webhook: la cartella nasce leggibile solo dal proprietario.
"""
import json, os, re, sys
from pathlib import Path

QUI = os.path.dirname(os.path.abspath(__file__))


def main():
    with open(sys.argv[1], encoding="utf-8") as f:
        valori = json.load(f)
    uscita = sys.argv[2]
    segreto = valori.pop("WEBHOOK_FILE", None)
    if segreto and os.path.exists(segreto):
        with open(segreto) as f:
            valori["WEBHOOK"] = f.read().strip()
    nuovo = valori.pop("WEBHOOK_SENTINELLA_FILE", None)
    if nuovo and os.path.exists(nuovo):
        with open(nuovo) as f:
            valori["WEBHOOK_SENTINELLA"] = f.read().strip()
    os.umask(0o077)
    for cartella in ("systemd", "copia_proxmox", "sentinella"):
        os.makedirs(os.path.join(uscita, cartella), exist_ok=True)
        sorgente = Path(QUI, cartella)
        modelli = [p for p in sorgente.iterdir() if p.is_file()]
        if cartella == "sentinella":
            modelli = [p for p in modelli if p.suffix == ".json"]     # solo le automazioni, non il codice
        if cartella == "systemd":
            modelli.extend(sorgente.glob("*.service.d/*.conf"))
        for modello in sorted(modelli):
            nome = str(modello.relative_to(sorgente))
            testo = modello.read_text(encoding="utf-8")
            mancano = set()

            def metti(m):
                if m.group(1) not in valori:
                    mancano.add(m.group(1))
                return valori.get(m.group(1), m.group(0))
            testo = re.sub(r"@([A-Z][A-Z_]+)@", metti, testo)
            if mancano:
                print("%s: saltato, manca %s" % (nome, ", ".join(sorted(mancano))))
                continue
            Path(uscita, cartella, nome).parent.mkdir(parents=True, exist_ok=True)
            with open(os.path.join(uscita, cartella, nome), "w", encoding="utf-8") as f:
                f.write(testo)
    print("Preparati in", uscita)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main()
