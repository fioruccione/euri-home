"""Esegue i casi noti del motore temporale. Solo libreria standard: gira anche con Python 3.8, senza pytest.
Uso diretto: python3 prova_casi.py CARTELLA_CON_EURI_CORE CARTELLA_CASI (il fuso e' quello del computer, che deve essere Europe/Rome)"""
import json
import re
import sys
from datetime import datetime, timedelta, timezone

ZERO = datetime(1970, 1, 1, tzinfo=timezone.utc)


def us(iso):
    """ISO con scostamento -> microsecondi, senza usare il motore."""
    m = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?([+-])(\d\d):(\d\d)", iso)
    d = datetime.strptime(m[1], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc) - ZERO
    scarto = timedelta(hours=int(m[4]), minutes=int(m[5])) * (1 if m[3] == "+" else -1)
    return (d - scarto) // timedelta(microseconds=1) + int(((m[2] or ".0")[1:] + "000000")[:6])


def riferimento(t, x):
    if isinstance(x, dict):
        return t.istante(us(x["istante"]), x["serie"], x["posto"])
    return t.istante(us(x)) if isinstance(x, str) else t.periodo(us(x[0]), us(x[1]))


def contesto(t, zona, caso, base):
    nome = caso.get("zona", base["zona"]); altre = base.get("altre_zone", []) if caso.get("zone_iana") else []
    return t.contesto(us(caso.get("adesso", base["adesso"])), zona(nome), {k: riferimento(t, x) for k, x in caso.get("rif", {}).items()},
                      tuple(zona(n) for n in altre))


def uguale(atteso, vero):
    if isinstance(atteso, str) and type(vero) is int:
        return us(atteso) == vero
    if isinstance(atteso, list):
        return isinstance(vero, list) and len(atteso) == len(vero) and all(uguale(a, b) for a, b in zip(atteso, vero))
    if isinstance(atteso, dict):
        return isinstance(vero, dict) and set(atteso) == set(vero) and all(uguale(v, vero[k]) for k, v in atteso.items())
    return type(atteso) is type(vero) and atteso == vero


def controlla(t, zona, caso, base):
    """Le differenze fra atteso e ottenuto; vuoto = caso superato. La stessa richiesta, ripetuta, deve dare lo stesso esito."""
    c = contesto(t, zona, caso, base); r = t.esegui(c, caso["richiesta"])
    json.dumps(r)                          # l'esito viaggia fra componenti
    return ["%s: atteso %r, ottenuto %r" % (k, v, r.get(k, "(manca)")) for k, v in caso["atteso"].items() if k not in r or not uguale(v, r[k])] + (
        [] if t.esegui(c, caso["richiesta"]) == r else ["esito diverso ripetendo la richiesta"])


def controlla_segnaposti(t, s, zona, dati, caso):
    c = contesto(t, zona, {"rif": dati["rif"]}, dati)
    fissa = dict(unita="MINUTO", arrotondamento="DIFETTO")
    gestori = {"ora": lambda rif: t.esegui(c, dict(fissa, op="ORA", rif=rif)), "misura": None,
               "durata": lambda da, a="ADESSO": t.esegui(c, dict(fissa, op="DURATA", da=da, a=a, base="TRASCORSO"))}
    r = s.componi(caso["testo"], gestori, caso["nucleo"])
    d = [] if len(r["parti"]) == len(caso["atteso"]) else ["parti: %r" % r["parti"]]
    d += ["%s: atteso %r, ottenuto %r" % (k, v, p.get(k)) for a, p in zip(caso["atteso"], r["parti"]) for k, v in a.items() if p.get(k) != v]
    return d + ([] if "mancanti" not in caso or r["mancanti"] == caso["mancanti"] else ["mancanti: %r" % r["mancanti"]])


def controlla_periodo(t, pe, zona, dati, caso):
    c = t.contesto(us(caso.get("adesso", dati["adesso"])), zona(dati["zona"])); r = pe.risolvi(c, pe.Periodo(*caso["p"]))
    atteso = {k: caso[k] for k in ("inizio", "fine", "corrente_da") if k in caso}; atteso["stato"] = caso.get("stato", "OK")
    return ["%s: atteso %r, ottenuto %r" % (k, v, r.get(k, "(manca)")) for k, v in atteso.items() if k not in r or not uguale(v, r[k])]


def controlla_frase(t, leggi, zona, dati, caso):
    c = t.contesto(us(dati["adesso"]), zona(dati["zona"])); p = leggi(caso["t"], t.data_locale(c.adesso, c.zona))
    atteso = tuple(caso["p"]) + (1, None, None)[len(caso["p"]) - 1:]
    return [] if p == atteso else ["atteso %r, ottenuto %r" % (atteso, p)]


if __name__ == "__main__":
    sys.path.insert(0, sys.argv[1])
    import fuso_sistema
    from euri_core import periodi, segnaposti, temporale
    from euri_core.lang_it.periodi import leggi
    zona = lambda n: fuso_sistema.zona(temporale.Zona, n)
    a, b, dopo = (json.load(open(sys.argv[2] + "/" + f, encoding="utf-8")) for f in ("casi_temporali.json", "casi_segnaposti.json", "casi_temporali_dopo.json"))
    per = json.load(open(sys.argv[2] + "/casi_periodi.json", encoding="utf-8"))
    fatti = male = 0
    for caso in a["casi"] + dopo["casi"] + b["casi"]:
        d = controlla(temporale, zona, caso, a["predefiniti"]) if "richiesta" in caso else controlla_segnaposti(temporale, segnaposti, zona, b, caso)
        fatti += 1; male += bool(d)
        if d: print(caso["nome"], d)
    for caso in per["chiavi"] + per["frasi"]:
        d = controlla_periodo(temporale, periodi, zona, per, caso) if "t" not in caso else controlla_frase(temporale, leggi, zona, per, caso)
        fatti += 1; male += bool(d)
        if d: print(caso["p"], caso.get("t"), d)
    print("Python %s: %d casi, %d falliti" % (sys.version.split()[0], fatti, male)); sys.exit(bool(male))
