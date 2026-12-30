#!/bin/bash
# Riapre l'ultima copia di Euri in una cartella temporanea e la controlla.
# Non modifica le copie. Uso dal Mac: ssh root@PROXMOX bash -s < prova_ripristino.sh
set -euo pipefail
DIR=${DIR:-/mnt/euri-copie}
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
F=$(ls "$DIR"/euri-*.tar.gz | tail -1)
echo "Copia: $F"
tar -xzf "$F" -C "$T" --no-same-owner
(cd "$T/euri" && sha256sum --quiet -c SHA256SUMS && echo "Impronte dei file: ok")
python3 - "$T/euri/home.db" <<'P'
import sqlite3, sys
c = sqlite3.connect(sys.argv[1])
esito = c.execute("pragma integrity_check").fetchone()[0]
print("Integrita':", esito)
if esito != "ok":
    sys.exit("LA COPIA E' DANNEGGIATA")
tt = [t for (t,) in c.execute("select name from sqlite_master where type='table' and sql not like '%VIRTUAL%'").fetchall()]
print(len(tt), "tabelle", sum(c.execute('select count(*) from "%s"' % t).fetchone()[0] for t in tt), "righe")
P
if command -v zpool >/dev/null; then zpool status -v archivio; fi
