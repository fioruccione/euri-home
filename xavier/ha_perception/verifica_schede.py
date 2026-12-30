"""Confronta le schede dell'impianto con le automazioni di adesso e segna "sospesa" quelle da rileggere. Si lancia a mano dal
computer di chi amministra, con una chiave di Home Assistant che possa leggere le automazioni: Euri non la possiede.
Solo letture verso Home Assistant. Uso: verifica_schede.py URL FILE_CHIAVE schede.json [--scrivi]"""
from datetime import date
import hashlib, json, os, sys, urllib.request

import schede


def impronta(automazione):
    """La descrizione si puo' ritoccare senza cambiare l'impianto."""
    return hashlib.sha256(json.dumps({k: v for k, v in automazione.items() if k != "description"}, sort_keys=True,
                                     ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def confronta(elenco, stati, automazioni):
    """{id: motivo} delle schede che non corrispondono piu'."""
    st, r = {e["entity_id"]: e for e in stati}, {}
    for s in elenco:
        m = schede.cambiata(dict(s, sospesa=None), st)
        for eid, era in (s.get("impronte") or {}).items():
            if not m and impronta(automazioni.get(eid) or {}) != era:
                m = "l'automazione %s e' cambiata" % s["dipende"][eid]["nome"]
        if m:
            r[s["id"]] = m
    return r


def main(url, chiave, percorso, scrivi):
    with open(os.path.expanduser(chiave)) as f:
        t = f.read().strip()

    def leggi(u):
        q = urllib.request.Request(url + u, headers={"Authorization": "Bearer " + t})
        with urllib.request.urlopen(q, timeout=15) as x:
            return json.load(x)
    with open(percorso, encoding="utf-8") as f:
        tutto = json.load(f)
    stati = leggi("/api/states"); st = {e["entity_id"]: e for e in stati}
    ids = {eid for s in tutto["schede"] for eid in s.get("impronte") or {} if eid in st}
    motivi = confronta(tutto["schede"], stati, {e: leggi("/api/config/automation/config/%s" % st[e]["attributes"]["id"]) for e in ids})
    for s in tutto["schede"]:
        print("%-16s %s" % (s["id"], motivi.get(s["id"], "ok")))
        s.pop("sospesa", None)
        if s["id"] in motivi:
            s["sospesa"] = "%s (notato il %s)" % (motivi[s["id"]], date.today().strftime("%d/%m/%Y"))
    if scrivi:
        n = percorso + ".nuovo"
        with os.fdopen(os.open(n, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(tutto, f, ensure_ascii=False, indent=1)
        os.replace(n, percorso)
    return 1 if motivi else 0


if __name__ == "__main__":
    a = [x for x in sys.argv[1:] if x != "--scrivi"]
    sys.exit(main(a[0].rstrip("/"), a[1], a[2], "--scrivi" in sys.argv))
