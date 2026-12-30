"""Frasi italiane sulle conclusioni del registro. Qui si scrive soltanto: chi decide usa i codici di schede.py e non rilegge mai queste
frasi. Per un'altra lingua serve un file come questo, non un'altra logica."""

ANONIMA = {"nome": "questa automazione", "di": "di questa automazione"}      # quando la scheda non dice come si chiama la causa

FERMATA = {"NON_NOTA": "l'ora in cui si e' fermata adesso non si legge",
           "IN_MOVIMENTO": "adesso il conto dei minuti avanza, quindi non risulta ferma",
           "NOTA": "il conto dei minuti e' fermo dalle {ferma_dalle}"}

ESITI = {"NON_LEGGIBILE": "non si puo' ne' confermare ne' escludere",
         "CAUSA": "gli orari coincidono, la fermata e' {di}",
         "NIENTE_DA_SPIEGARE": "nessuna fermata da spiegare",
         "FERMATA_NON_NOTA": "per una fermata di adesso non si puo' ne' confermare ne' escludere",
         "DOPO": "{nome} e' scattato dopo, non e' la causa della fermata",
         "NON_COPERTO": "il registro non copre quel momento, quindi non si puo' ne' confermare ne' escludere",
         "ESCLUSA": "il registro copre quel momento e non c'e' nessuna pausa comandata, quindi non e' stato {nome}; la causa vera non e' nota"}


# "non misurato" si puo' dire solo con una prova; negli altri casi si dice dove si ferma il dato
DISPONIBILITA = {"ORA_NON_LEGGIBILE": "di solito si legge, adesso non arriva",
                 "NON_PASSATO": "Home Assistant ce l'ha, ma a Euri non viene passato",
                 "NON_IN_HA": "l'apparecchio lo conosce, ma in Home Assistant non arriva",
                 "NON_IN_HA_DISPOSITIVO_IGNOTO": "non si sa se ci sia qualcosa che lo misura: in Home Assistant non arriva",
                 "NON_VERIFICATO": "a Euri non arriva; se esista altrove non e' stato verificato",
                 "NON_MISURATO": "verificato, nessuno lo misura"}


def disponibilita(coppie):
    """[(voce, codice)] -> una riga: i dati fermi nello stesso punto stanno insieme. Quelli leggibili non si nominano."""
    g = {}
    for v, k in coppie:
        if k in DISPONIBILITA: g.setdefault(k, []).append(v["che"] + (" (%s)" % v["nota"] if v.get("nota") else ""))
    return "; ".join("%s: %s" % (", ".join(c), DISPONIBILITA[k]) for k, c in g.items())


def conclusione(v):
    """La frase di un esito, oppure None se quell'esito non conclude niente."""
    if v["esito"] not in ESITI:
        return None
    return ESITI[v["esito"]].format(**(v.get("causa") or ANONIMA)) + ("; " + v["in_corso"] if v.get("in_corso") else "")


def riscontro(v):
    """La riga intera: che cosa si e' guardato, che cosa si e' trovato, che cosa se ne conclude."""
    if v["esito"] == "NON_LEGGIBILE":
        return "%s: registro non leggibile adesso. Conclusione: %s" % (v["che"], conclusione(v))
    x = "%s: l'ultima alle %s" % (v["che"], v["ultima"])
    if v["esito"] == "DISATTIVATA":
        return x + "; adesso l'automazione e' disattivata"
    if v["esito"] == "SOLO_ULTIMA":
        return x + ", poi nessun'altra"
    return x + "; " + FERMATA[v["fermata"]].format(**v) + ". Conclusione: " + conclusione(v)
