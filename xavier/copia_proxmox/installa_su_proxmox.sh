#!/bin/bash
# Da eseguire come root sul Proxmox. Si puo' rilanciare senza danni.
# I valori tra chiocciole li compila xavier/prepara.py.
set -euo pipefail
POOL=archivio; DS=$POOL/euri; DIR=/mnt/euri-copie; K=/root/.ssh/euri_copia
[ "$(id -u)" = 0 ] || { echo "Serve root"; exit 1; }
[ "$(zpool list -H -o health $POOL)" = ONLINE ] || { echo "Pool $POOL non ONLINE: mi fermo"; exit 1; }
if ! zfs list "$DS" >/dev/null 2>&1; then
  [ ! -e "$DIR" ] || { echo "$DIR esiste gia': mi fermo"; exit 1; }
  zfs create -o mountpoint="$DIR" "$DS"
fi
[ "$(zfs get -H -o value mountpoint "$DS")" = "$DIR" ] || { echo "$DS ha un altro mountpoint: mi fermo"; exit 1; }
mountpoint -q "$DIR" || { echo "$DIR non montata: mi fermo"; exit 1; }
chmod 700 "$DIR"
mkdir -p /root/.ssh; chmod 700 /root/.ssh
[ -f "$K" ] || ssh-keygen -q -t ed25519 -N '' -C copia-euri-proxmox -f "$K"
echo '@XAVIER_IP@ @XAVIER_CHIAVE@' > /root/.ssh/euri_copia_known_hosts
cat > /usr/local/sbin/copia-euri <<'S'
#!/bin/bash
# Copia giornaliera dell'archivio di Euri: 30 giorni, piu' una al mese per 12 mesi.
set -euo pipefail
umask 077
DIR=/mnt/euri-copie
mountpoint -q "$DIR" || { echo "$DIR non montata"; exit 1; }
T=$(mktemp -d "$DIR/.in-corso-XXXXXX"); trap 'rm -rf "$T"' EXIT
ssh -T -i /root/.ssh/euri_copia -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=20 \
    -o ServerAliveInterval=15 -o StrictHostKeyChecking=yes \
    -o UserKnownHostsFile=/root/.ssh/euri_copia_known_hosts \
    @XAVIER_UTENTE@@@XAVIER_IP@ > "$T/copia.tar.gz"
mkdir "$T/prova"
tar -xzf "$T/copia.tar.gz" -C "$T/prova" --no-same-owner
[ -s "$T/prova/euri/home.db" ] || { echo "archivio mancante nella copia"; exit 1; }
(cd "$T/prova/euri" && sha256sum --quiet -c SHA256SUMS)
F="$DIR/euri-$(date +%Y%m%d-%H%M%S).tar.gz"
mv "$T/copia.tar.gz" "$F"
M="$DIR/mese-$(date +%Y%m).tar.gz"
[ -e "$M" ] || cp "$F" "$M"
# si sfoltisce solo dopo una copia riuscita
ls -1 "$DIR"/euri-*.tar.gz | sort -r | tail -n +31 | xargs -r rm -f --
ls -1 "$DIR"/mese-*.tar.gz | sort -r | tail -n +13 | xargs -r rm -f --
echo "Copia riuscita e verificata: $F ($(du -h "$F" | cut -f1))"
S
chmod 700 /usr/local/sbin/copia-euri
cat > /etc/systemd/system/copia-euri.service <<'S'
[Unit]
Description=Copia dell'archivio di Euri dallo Xavier
After=network-online.target zfs-mount.service
Wants=network-online.target
[Service]
Type=oneshot
ExecStart=/usr/local/sbin/copia-euri
TimeoutStartSec=15min
S
cat > /etc/systemd/system/copia-euri.timer <<'S'
[Unit]
Description=Copia giornaliera dell'archivio di Euri
[Timer]
OnCalendar=*-*-* 04:00:00
Persistent=true
[Install]
WantedBy=timers.target
S
systemctl daemon-reload
echo "Installato (la copia automatica non e' ancora attiva)."
echo "Chiave PUBBLICA da passare a Claude:"
cat "$K.pub"
