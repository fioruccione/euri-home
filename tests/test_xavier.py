"""I test dei servizi dello Xavier (unittest, solo stdlib) girano insieme agli altri: qui si lanciano."""
import pathlib
import re
import subprocess
import sys

import pytest

XAVIER = pathlib.Path(__file__).resolve().parents[1] / "xavier"


@pytest.mark.parametrize("cartella, almeno", [("euri_webapp/service", 50), ("ha_perception", 3), ("copia_proxmox", 4)])
def test_servizi_dello_xavier(cartella, almeno):
    r = subprocess.run([sys.executable, "-m", "unittest"], cwd=XAVIER / cartella, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, timeout=120)
    testo = r.stdout.decode(errors="replace")
    assert r.returncode == 0, testo[-3000:]
    assert int(re.search(r"Ran (\d+) test", testo).group(1)) >= almeno


def test_sentinella():
    """Questi sono scritti per pytest; in un processo a parte, perche' i nomi dei moduli sono quelli del servizio."""
    r = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=XAVIER / "sentinella", stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, timeout=120)
    testo = r.stdout.decode(errors="replace")
    assert r.returncode == 0, testo[-3000:]
    assert int(re.search(r"(\d+) passed", testo).group(1)) >= 20
