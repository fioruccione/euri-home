"""Le prove girano sulla casa inventata, anche dove esiste la configurazione vera."""
import os
import pathlib

os.environ["EURI_CASA"] = str(pathlib.Path(__file__).resolve().parents[1] / "config" / "casa.esempio.json")
