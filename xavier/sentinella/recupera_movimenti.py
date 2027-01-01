#!/usr/bin/env python3
"""Una volta sola, all'installazione: copia nel registro i movimenti che Home Assistant ricorda ancora. Da Home Assistant legge soltanto.

Uso: recupera_movimenti.py <registro.db>        Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
import datetime as dt, os, sys, urllib.parse as up

QUI = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [QUI, os.environ.get("HA_PERCEPTION") or os.path.join(QUI, "..", "ha_perception")]
from guardia import ASSENTI, Guardia                       # noqa: E402
from movimenti import GIORNI, Registro                     # noqa: E402


def recupera(reg, g, storie, adesso):
    """``storie``: liste di cambiamenti come le da' Home Assistant. Restituisce quanti movimenti nuovi per sensore."""
    conta = {}
    for righe in storie:
        i = righe[0].get("entity_id") if righe else None; come = reg.ids.get(i); prima = None
        for r in righe:
            v = r.get("state")
            if v in ASSENTI or come is None: continue
            if come == "orario": t = g._quando(v, adesso)
            else: t = dt.datetime.fromisoformat(r["last_changed"].replace("Z", "+00:00")).timestamp() if v == "on" and prima == "off" else None
            prima = v
            if t is not None and t > adesso - GIORNI * 86400 and reg.aggiungi(i, t, "storia"): conta[i] = conta.get(i, 0) + 1
    return conta


def main():
    import ha_read as h
    c = h._casa()["sentinella"]; reg = Registro(sys.argv[1], c["sensori"]); ora = dt.datetime.now().astimezone()
    storie = h._get("/api/history/period/%s?end_time=%s&filter_entity_id=%s&minimal_response&no_attributes" % (up.quote((ora - dt.timedelta(days=30)).isoformat()), up.quote(ora.isoformat()), ",".join(reg.ids)))[1]
    print("recuperati:", recupera(reg, Guardia(c["sensori"], c.get("zona", "Europe/Rome")), storie, ora.timestamp()))


if __name__ == "__main__":
    main()
