#!/bin/bash
# Da eseguire come root sul Proxmox. Si puo' rilanciare senza danni.
# I valori tra chiocciole li compila xavier/prepara.py: quelli veri non stanno nel git.
set -euo pipefail
umask 077
[ "$(id -u)" = 0 ] || { echo "Serve root"; exit 1; }
[ -x /usr/local/sbin/copia-euri ] || { echo "Prima va installata la copia di Euri"; exit 1; }
mkdir -p /var/lib/copia-euri /etc/systemd/system/copia-euri.service.d
echo '@WEBHOOK@' > /root/.avviso_euri_webhook
# l'ora dell'ultima copia riuscita sta sull'SSD: si legge anche col pool fermo
if [ ! -e /var/lib/copia-euri/ultima ]; then
  F=$(ls /mnt/euri-copie/euri-*.tar.gz 2>/dev/null | tail -1 || true)
  [ -z "$F" ] || touch -r "$F" /var/lib/copia-euri/ultima
fi
cat > /etc/systemd/system/copia-euri.service.d/ultima.conf <<'S'
[Service]
ExecStartPost=/usr/bin/touch /var/lib/copia-euri/ultima
S
cat > /usr/local/sbin/avviso-euri <<'S'
#!/usr/bin/python3
"""Manda a Home Assistant lo stato del pool e l'eta' dell'ultima copia di Euri."""
import json, os, subprocess, time, urllib.request

ULTIMA = "/var/lib/copia-euri/ultima"


def zpool(*a):
    try:
        r = subprocess.run(["zpool", *a], stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=40)
        return r.stdout.decode(errors="replace").strip() if r.returncode == 0 else ""
    except Exception:
        return ""


pool = zpool("list", "-H", "-o", "health", "archivio") or "non leggibile"
if pool == "ONLINE" and "is healthy" not in zpool("status", "-x", "archivio"):
    pool = "ONLINE con errori"
ore = round((time.time() - os.path.getmtime(ULTIMA)) / 3600, 1) if os.path.exists(ULTIMA) else 999
dati = {"pool": pool, "copia_ore": ore}
with open("/root/.avviso_euri_webhook") as f:
    url = "@HA_URL@/api/webhook/" + f.read().strip()
r = urllib.request.Request(url, json.dumps(dati).encode(), {"Content-Type": "application/json"})
try:
    urllib.request.urlopen(r, timeout=20).read()
except Exception as e:
    raise SystemExit("Home Assistant non raggiunto: " + type(e).__name__)
print("Segnale inviato:", dati)
S
chmod 700 /usr/local/sbin/avviso-euri
cat > /etc/systemd/system/avviso-euri.service <<'S'
[Unit]
Description=Stato del pool e della copia di Euri verso Home Assistant
After=network-online.target
Wants=network-online.target
[Service]
Type=oneshot
ExecStart=/usr/local/sbin/avviso-euri
TimeoutStartSec=3min
S
cat > /etc/systemd/system/avviso-euri.timer <<'S'
[Unit]
Description=Segnale orario del Proxmox verso Home Assistant
[Timer]
OnBootSec=5min
OnCalendar=*-*-* *:10:00
[Install]
WantedBy=timers.target
S
chmod 644 /etc/systemd/system/avviso-euri.* /etc/systemd/system/copia-euri.service.d/ultima.conf
systemctl daemon-reload
systemctl start avviso-euri.service
systemctl enable --now avviso-euri.timer
journalctl -u avviso-euri.service -n 5 --no-pager -o cat
systemctl list-timers avviso-euri.timer copia-euri.timer --no-pager
zpool status archivio | grep -A1 scan
