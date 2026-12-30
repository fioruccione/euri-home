"""Configurazione guidata: dagli apparecchi trovati in Home Assistant alla carta della casa. Funzioni pure, senza rete ne' disco.

La configurazione approvata dalla persona e' l'unica fonte; la carta in Markdown si ricava da li' e non si modifica a mano.
Le proposte vengono da Home Assistant (area) o dal confronto fra il nome dell'apparecchio e i nomi delle stanze: nessuna regola di lingua.
"""
import re

COMANDI = {"light", "switch", "climate", "camera", "media_player", "cover", "lock", "vacuum", "fan", "humidifier", "water_heater", "valve", "lawn_mower", "alarm_control_panel", "siren"}
MISURE = {"temperature", "humidity", "power", "energy", "motion", "occupancy", "presence", "door", "window", "opening", "garage_door", "smoke", "gas", "moisture", "illuminance", "carbon_dioxide",
          "carbon_monoxide", "pm25", "vibration", "connectivity", "water", "pressure", "data_rate", "doorbell"}
FUORI, IGNORA, TUTTA = "altrove", "ignora", "casa"        # posti che non sono una stanza
SPECIALI = {FUORI, IGNORA, TUTTA}
MAX = 200
CARTA_MAX = 6000                                                    # come in euri_service.py: oltre, Euri non la userebbe


def riga(x, n=MAX):
    """Testo su una riga sola, senza caratteri che cambierebbero la struttura del Markdown."""
    return re.sub(r"\s+", " ", re.sub(r"[<>`#*|\[\]]", " ", str(x or ""))).strip()[:n]


def parole(x):
    return re.findall(r"\w+", str(x or "").casefold())


def raggruppa(entita):
    """Elementi di Home Assistant -> apparecchi. Tiene cio' che si comanda o misura qualcosa; stesso nome = stesso apparecchio, letto da due integrazioni."""
    disp = {}
    for x in entita:
        if x.get("d") and not x.get("h"):
            disp.setdefault(x["d"], []).append(x)
    gruppi = {}
    for d in sorted(disp):
        v = disp[d]
        tipi = {x["e"].split(".")[0] for x in v}
        classi = {x.get("c") for x in v if x["e"].split(".")[0] in ("sensor", "binary_sensor", "event")} & MISURE
        if not (tipi & COMANDI or classi):
            continue
        nome = riga(v[0].get("dn")) or d
        g = gruppi.setdefault(" ".join(parole(nome)) or d, dict(id=d, ids=[], nome=nome, aree=[], tipi=set()))
        g["ids"].append(d)
        g["aree"] += [a for a in sorted({x["a"] for x in v if x.get("a")}) if a not in g["aree"]]
        g["tipi"] |= (tipi & COMANDI) | classi
    return [dict(g, tipi=sorted(g["tipi"])) for _, g in sorted(gruppi.items())]


def nuova(trovati, aree, piani, persone):
    """Prima configurazione: soltanto proposte, niente e' confermato."""
    c = dict(versione=1, localita="", animali="", note=[], persone=[dict(nome=riga(p), ruolo="", vive_qui=True, telefono=False) for p in persone],
             piani=[dict(id="p%d" % i, nome=riga(p["nome"])) for i, p in enumerate(piani)], stanze=[], dispositivi={})
    di = {a: "p%d" % i for i, p in enumerate(piani) for a in p["aree"]}
    c["stanze"] = [dict(id="s%d" % i, nome=riga(a), piano=di.get(a, ""), altri_nomi=[], area=a) for i, a in enumerate(aree)]
    return aggiorna(c, trovati)


def per_nome(c, nome):
    """Stanze indicate dal nome: una parola conta solo se appartiene ai nomi di una stanza sola."""
    di = {}
    for s in c["stanze"]:
        for p in {p for n in [s["nome"]] + s["altri_nomi"] for p in parole(n) if len(p) > 3}:
            di.setdefault(p, set()).add(s["id"])
    return sorted({next(iter(di[p])) for p in parole(nome) if len(di.get(p, ())) == 1})


def proponi(c, t):
    """(stanza proposta, origine, stanze in contrasto)."""
    da_area = [s["id"] for s in c["stanze"] if set(t["aree"]) & set([s.get("area")] + s.get("aree_unite", []))]
    da_nome = per_nome(c, t["nome"])
    tutte = sorted(set(da_area) | set(da_nome))
    if len(tutte) == 1:
        return tutte[0], "home assistant" if da_area else "nome", []
    return "", "", tutte


def aggiorna(c, trovati):
    """Aggiunge gli apparecchi nuovi e rifa' le proposte; non tocca mai cio' che ha deciso la persona."""
    vecchi, usati, nuovi = c["dispositivi"], set(), {}
    stanze = {s["id"] for s in c["stanze"]} | SPECIALI
    for t in trovati:
        k = next((k for k, v in vecchi.items() if k not in usati and set(v["ids"]) & set(t["ids"])), None)
        v = dict(vecchi[k]) if k else dict(nome=t["nome"], nota="", stanza="", origine="")
        usati.add(k)
        if v.get("origine") != "persona" or v.get("stanza") not in stanze:
            v["stanza"], v["origine"], v["contrasto"] = proponi(c, t)
        v.update(ids=t["ids"], nome_ha=t["nome"], tipi=t["tipi"], trovato=True)
        nuovi[k or t["id"]] = v
    for k, v in vecchi.items():
        if k not in usati and v.get("origine") == "persona":
            nuovi[k] = dict(v, trovato=False)
    return dict(c, dispositivi=nuovi)


def controlla(c):
    """Rifiuta una configurazione malformata e ripulisce i testi."""
    if not isinstance(c, dict) or not all(isinstance(c.get(k), list) for k in ("persone", "piani", "stanze", "note")) or not isinstance(c.get("dispositivi"), dict):
        raise ValueError("configurazione incompleta")
    if len(c["stanze"]) > 100 or len(c["persone"]) > 30 or len(c["piani"]) > 20 or len(c["dispositivi"]) > 2000 or len(c["note"]) > 50:
        raise ValueError("configurazione troppo grande")
    o = dict(versione=1, localita=riga(c.get("localita")), animali=riga(c.get("animali")), note=[riga(n, 300) for n in c["note"] if riga(n)])
    o["persone"] = [dict(nome=riga(p.get("nome")), ruolo=riga(p.get("ruolo")), vive_qui=p.get("vive_qui") is True, telefono=p.get("telefono") is True) for p in c["persone"] if riga(p.get("nome"))]
    o["piani"] = [dict(id=str(p["id"]), nome=riga(p.get("nome"))) for p in c["piani"] if riga(p.get("nome"))]
    piani = {p["id"] for p in o["piani"]}
    o["stanze"] = [dict(id=str(s["id"]), nome=riga(s.get("nome")), piano=s.get("piano") if s.get("piano") in piani else "", area=s.get("area"), aree_unite=[str(a) for a in s.get("aree_unite", [])],
                        altri_nomi=[riga(n) for n in s.get("altri_nomi", []) if riga(n)]) for s in c["stanze"] if riga(s.get("nome"))]
    stanze = [s["id"] for s in o["stanze"]]
    if len(set(stanze)) != len(stanze) or len(piani) != len(o["piani"]) or set(stanze) & (SPECIALI | {""}):
        raise ValueError("identificativi ripetuti")
    o["dispositivi"] = {}
    for k, v in c["dispositivi"].items():
        s = v.get("stanza") if v.get("stanza") in set(stanze) | SPECIALI else ""
        o["dispositivi"][str(k)] = dict(nome=riga(v.get("nome")) or riga(v.get("nome_ha")), nome_ha=riga(v.get("nome_ha")), nota=riga(v.get("nota")), stanza=s, ids=[str(i) for i in v.get("ids", [])], tipi=[riga(t) for t in v.get("tipi", [])],
                                       origine=(v.get("origine") if v.get("origine") in ("persona", "home assistant", "nome") else "") if s else "", contrasto=[x for x in v.get("contrasto", []) if x in stanze], trovato=v.get("trovato") is not False)
    return o


def dubbi(c):
    """Cio' che solo la persona puo' decidere."""
    nome = {s["id"]: s["nome"] for s in c["stanze"]}
    d = [dict(passo="stanze", testo="A che piano è: %s?" % s["nome"]) for s in c["stanze"] if not s["piano"]]
    for v in c["dispositivi"].values():
        if not v["stanza"]:
            d.append(dict(passo="dispositivi", testo="Dove si trova: %s?%s" % (v["nome"], " Gli indizi dicono " + " oppure ".join(nome[x] for x in v["contrasto"]) + "." if v["contrasto"] else "")))
        elif not v["trovato"]:
            d.append(dict(passo="dispositivi", testo="%s non risulta più in Home Assistant: c'è ancora?" % v["nome"]))
    return d


def carta(c):
    """Configurazione -> Markdown breve per Euri. Cio' che non e' deciso viene dichiarato, mai indovinato."""
    r = ["# Carta della casa", "", "Fatti stabili confermati dalla famiglia. Lo stato di adesso arriva dai sensori."]
    if c["persone"] or c["animali"]:
        r += ["", "## Chi ci abita"] + ["- %s%s%s" % (p["nome"], ", " + p["ruolo"] if p["ruolo"] else "", "" if p["vive_qui"] else " (non vive qui)") for p in c["persone"]]
        r += ["- Animali: " + c["animali"]] if c["animali"] else []
    if c["persone"]:                            # che cosa si puo' sapere e' un fatto stabile: senza, "non risulta" diventa "non c'e'"
        visti, altri = ([p["nome"] for p in c["persone"] if p["telefono"] is x] for x in (True, False))
        r += ["- Chi è in casa adesso: " + " ".join(["si vede solo dal telefono di %s." % ", ".join(visti)] * bool(visti) + ["Di %s non arriva nessun segnale: può esserci o non esserci, non si sa." % ", ".join(altri)] * bool(altri))]
    r += ["", "## Dov'è", c["localita"]] if c["localita"] else []
    di = {}
    for v in c["dispositivi"].values():
        di.setdefault(v["stanza"], []).append(v["nome"] + (" (%s)" % v["nota"] if v["nota"] else ""))
    voce = lambda s: "- %s%s%s" % (s["nome"], " (anche: %s)" % ", ".join(s["altri_nomi"]) if s["altri_nomi"] else "", ": " + ", ".join(sorted(di[s["id"]], key=str.casefold)) if di.get(s["id"]) else "")
    r += ["", "## Com'è fatta"] if c["stanze"] else []
    for p in c["piani"] + [dict(id="", nome="Piano non indicato")]:
        s = [voce(s) for s in c["stanze"] if s["piano"] == p["id"]]
        r += ["", "### " + p["nome"]] + s if s else []
    if di.get(TUTTA):
        r += ["", "## Per tutta la casa", ", ".join(sorted(di[TUTTA], key=str.casefold)) + "."]
    if di.get(FUORI):
        r += ["", "## Non in questa casa", "Si leggono da qui ma sono altrove: " + ", ".join(sorted(di[FUORI], key=str.casefold)) + "."]
    if di.get(""):
        r += ["", "## Posizione non nota", ", ".join(sorted(di[""], key=str.casefold)) + "."]
    r += ["", "## Da sapere"] + ["- " + n for n in c["note"]] if c["note"] else []
    return "\n".join(r) + "\n"
