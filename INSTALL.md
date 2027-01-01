# Manual setup

Start in a fresh checkout. The code targets a private household network and an Italian conversation. The standalone configuration page runs on a laptop. The full deployment described below targets a Jetson AGX Xavier with a systemd user session.

## Explore the configuration page

From the repository root, use a private directory outside the checkout. The printed link contains a temporary access code. Open it on the same machine.

```sh
umask 077
python3 -m configura.servizio "$HOME/.local/share/euri-preview"
```

You can explore the page before connecting Home Assistant. Stop it with Ctrl+C. Connecting stores a separate credential in `collegamento.json`. The discovery step uses Home Assistant's template API and may need an administrator token. Only connect to a trusted server. The administration page and its private directory need the same protection as the token.

## Prepare the Xavier

In this example, the service account owns a dedicated directory `/opt/euri`. Place the checkout in `/opt/euri/euri-home`. Use Python 3.10 or later for the memory and history environment. The web and speech services use the system Python. The reference Xavier used Python 3.8 for these services.

```sh
cd /opt/euri/euri-home
umask 077
python3.10 -m venv .venv
.venv/bin/python -m pip install dateparser==1.5.1 'jsonschema>=4' 'websockets>=13' 'pyyaml>=6'
mkdir -p dati/configura /opt/euri/.strumenti
cp -n config/casa.esempio.json config/casa.json
cp -n config/sensors.esempio.yaml config/sensors.yaml
cp -n config/installazione.esempio.json config/installazione.json
```

1. Adapt the synthetic rooms, Home Assistant URL, identities and entity IDs in `casa.json`. Map historical sensors in `sensors.yaml`. The house description approved in the web interface supplements these files. Each new sensor still needs a mapping. If the home lacks solar panels, gas or a monitored air conditioner, list them in `impianti_assenti`, for example `["fotovoltaico", "gas"]`, and remove their sensors. Euri then leaves them out, which is different from a sensor that stopped reporting. The optional `schede.esempio.json` illustrates how to describe equipment.
2. Store the Home Assistant reading token in `/opt/euri/.strumenti/ha_token` with mode 600. Use the minimum permissions for the desired readings. The scheduled job writes the archive in `dati/`.
3. Edit `installazione.json`. Set BASE, account and addresses to match your installation. RETE is the allowed household subnet in CIDR notation. Replace all example values before enabling network services.
4. Prepare [llama.cpp](xavier/cuda/README.md) under `/opt/euri/llama.cpp` and place the main and MTP GGUF files in `/opt/euri/modelli`. Match their filenames to [the model service](xavier/systemd/gemma4-serve.service). Obtain weights separately under the applicable model terms. Check the CUDA library paths for your installation. The patches in `xavier/cuda` are for the Xavier only. On other hardware use an unpatched llama.cpp and adapt the model service.
5. The service templates expect `euri_webapp`, `ha_perception` and the configuration module in the layout below. These link commands assume a new installation.

```sh
ln -s /opt/euri/euri-home/xavier/euri_webapp /opt/euri/euri_webapp
ln -s /opt/euri/euri-home/xavier/ha_perception /opt/euri/ha_perception
python3 xavier/prepara.py config/installazione.json pronti/
```

The optional backup templates may be skipped if a webhook is missing. Keep generated files private. For a first administrator, create a fresh profile file via an interactive PIN prompt. The example profile ships disabled.

```sh
.venv/bin/python - <<'PY'
import getpass, json, os, sys
from pathlib import Path
directory = Path("xavier/euri_webapp/service")
sys.path.insert(0, str(directory))
from accessi import pin_valido, _sigilla
pin = pin_valido(getpass.getpass("Administrator PIN (4 to 8 digits): "))
if pin != getpass.getpass("Repeat PIN: "):
    raise SystemExit("PIN mismatch")
os.umask(0o077)
with (directory / "profiles.test.json").open("x") as f:
    json.dump({"admin": {"display": "Admin", "level": "admin", "pin_hash": _sigilla(pin)}}, f)
PY
```

## Bring up text chat first

Review generated paths. On a new deployment, install the following user units and start them as the service account.

```sh
mkdir -p ~/.config/systemd/user
for unit in gemma4-serve euri-gemma euri-mem ha-casa euri-web euri-ingest
do
    cp -n "pronti/systemd/$unit.service" ~/.config/systemd/user/
done
cp -n pronti/systemd/euri-ingest.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user start gemma4-serve.service
```

Wait for the local model server at `http://127.0.0.1:8081/health` to report ready. Then run the following.

```sh
systemctl --user start euri-gemma euri-mem ha-casa euri-web
systemctl --user start euri-ingest.timer
```

Open `http://127.0.0.1:8800/` on the Xavier or through an SSH tunnel. The login page displays active profile names. Use the administrator account to open **Configura la casa**. Entering a discovery token in the integrated page requires the HTTPS setup below. Check a current reading against Home Assistant and confirm that the history archive is accumulating samples. These commands start the services for the current session. Choose persistence settings appropriate to the host.

## Add voice on the private network

The reference setup uses two separate ARM64 Python module directories with NumPy and sherpa-onnx. The transcription benchmark used sherpa-onnx 2.0.4 with Parakeet v3, and synthesis used 1.10.46 with Italian Paola medium. Provide builds matching the system Python ABI. See [the voice loader](xavier/euri_webapp/voce/voci.py) for exact file discovery.

| Under `/opt/euri/euri-voce/` | Contents |
|---|---|
| `moduli-ascolto/`, `moduli-parola/` | Importable modules for recognition and synthesis respectively |
| `modelli/parakeet/` | encoder.int8.onnx, decoder.int8.onnx, joiner.int8.onnx, tokens.txt and any external weights |
| `modelli/paola/` | Paola ONNX model, its JSON settings, tokens.txt and espeak-ng-data |
| `certificato/` | euri.pem, euri.key and euri-home.cer |

Use a server certificate valid for the LAN hostname or IP and a trusted CA. Protect the private key. Verify the CA independently before trusting it on a phone. Keep the ports on the private network.

```sh
cp -n pronti/systemd/euri-ascolto.service pronti/systemd/euri-parola.service ~/.config/systemd/user/
mkdir -p ~/.config/systemd/user/euri-web.service.d
cp -n pronti/systemd/euri-web.service.d/voce.conf ~/.config/systemd/user/euri-web.service.d/
systemctl --user daemon-reload
systemctl --user start euri-ascolto euri-parola
systemctl --user restart euri-web
```

Connect from the phone over HTTPS on port 8801. Grant microphone access to the page and use a family profile. A session identifies the logged-in account. Anyone speaking near an active microphone may be heard.

## Add the sentinel (optional)

The sentinel listens to the sensors listed under `sentinella.sensori` in `casa.json` and sends a phone notification through Home Assistant. It works only after a person switches it on, until the time they choose. It reads sensors and cannot control devices. Sensors marked `conserva: true` also keep the place and time of each movement for 90 days, even while the sentinel is off. Tell the people who live there, and leave out living spaces.

Choose a long random webhook ID. Keep it outside the checkout.

```sh
umask 077
mkdir -p /opt/euri/sentinella/privato
ln -s /opt/euri/euri-home/xavier/sentinella/*.py /opt/euri/sentinella/
python3 -c 'import secrets; print(secrets.token_hex(32))' > /opt/euri/sentinella/privato/webhook
```

In `installazione.json`, set `WEBHOOK_SENTINELLA_FILE` to `/opt/euri/sentinella/privato/webhook` and `TELEFONO` to the notification service of your phone. Run `prepara.py` again. Create two Home Assistant automations by pasting `pronti/sentinella/automazione_avviso.json` and `automazione_battito.json` into the YAML editor, which accepts JSON. The second one warns you if the sentinel stops while it is on. Then start the service.

```sh
cp -n pronti/systemd/euri-sentinella.service ~/.config/systemd/user/
mkdir -p ~/.config/systemd/user/euri-web.service.d
cp -n pronti/systemd/euri-web.service.d/sentinella.conf ~/.config/systemd/user/euri-web.service.d/
systemctl --user daemon-reload
systemctl --user start euri-sentinella
systemctl --user restart euri-web
```

Switch it on from the web app and trigger each sensor once. Home Assistant accepts calls to unknown webhooks without an error, so only a notification on the phone proves that the path works. The sentinel is a convenience. Do not use it as an alarm system.

## Preview limits

This manual setup has yet to be exercised from an empty Xavier. The published package changes guest data access, the HTTP bind address, service configuration and the ingestion command relative to the reference household installation. The measurements in the CUDA notes come from the reference engine. Backups and device-specific certificates require local configuration.
