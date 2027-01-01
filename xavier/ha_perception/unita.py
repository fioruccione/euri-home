"""Unita' di misura dei valori letti adesso. Una misura con l'unita' sbagliata non si converte a occhio: si scarta.

Chi non dichiara l'unita' e' preso per buono, come prima. Solo libreria standard (Python di sistema).
Licenza: Apache-2.0 (codice nuovo di Euri Home)."""

_POTENZA = {"W": 1.0, "w": 1.0, "kW": 1000.0, "kw": 1000.0, "KW": 1000.0, "MW": 1e6, "mW": 0.001}
#: per ogni tipo di voce del catalogo: unita' accettata -> conversione verso quella mostrata
_ALTRE = {
    "temperatura": {"°C": lambda v: v, "°F": lambda v: (v - 32) * 5 / 9, "K": lambda v: v - 273.15},
    "umidita": {"%": lambda v: v}, "percentuale": {"%": lambda v: v},
    "minuti": {"min": lambda v: v, "s": lambda v: v / 60, "h": lambda v: v * 60},
    "portata": {"m³/h": lambda v: v, "m3/h": lambda v: v},
    "velocita": {"KiB/s": lambda v: v},
}


def watt(valore, unita):
    """Valore in watt, oppure None se l'unita' non e' di potenza (per esempio un contatore in kWh)."""
    k = _POTENZA.get(unita) if unita else 1.0
    return None if k is None else valore * k


def misura(tipo, valore, unita):
    """Valore nell'unita' che si mostra per quel tipo, oppure None se l'unita' non c'entra."""
    f = _ALTRE.get(tipo)
    if not unita or f is None:
        return valore
    return f[unita](valore) if unita in f else None
