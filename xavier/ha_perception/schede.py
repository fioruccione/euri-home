"""Schede dell'impianto: che cosa SONO le cose di casa, a che cosa sono collegate e che cosa non si puo' sapere.
Separate dai valori dei sensori (catalogo.py) e dai ricordi delle persone. Si scrivono a mano in schede.json: nessun
modello le inventa e nessun modello specifico le usa. Nessuna rete, nessuna scrittura: riceve gli stati gia' letti.

Ogni affermazione porta origine e data di verifica. Una scheda dipende da certe entita': se una sparisce, cambia nome o
unita', la scheda e' sospesa: il suo contenuto non si usa piu' e resta solo come storia. Il contenuto delle automazioni qui non si vede: lo confronta
verifica_schede.py, che segna le schede con "sospesa"."""
import json, os, re
from datetime import date, datetime, timedelta

import disponibilita, fatti, schede_it
from catalogo import RIAVVIO, _num, _ora, _quando, pulisci

MAX_SCHEDE = 3
ORIGINI = {"configurazione": "letto dalla configurazione di Home Assistant", "utente": "annotato a mano nella configurazione",
           "misura": "ricavato dalle misure", "ipotesi": "ipotesi non confermata"}
LIVELLI = {"comando": "comando inviato", "stato": "stato letto", "effetto": "effetto verificato"}
LEGAMI = {"causa": "agisce su", "insieme": "capita insieme a, causa non dimostrata:"}
# parti di una casa di cui si puo' parlare senza che esista una scheda
_PARTI = re.compile(
    r"\b(salvavita|differenziale|magnetotermico|quadro elettrico|messa a terra|impianto [a-z]+|termosifon[ei]|radiator[ei]|tubature|"
    r"addolcitore|autoclave|cappotto|infissi|inverter|accumulo|forno|frigo(?:rifero)?|congelatore|phon|scaldabagno|boiler|antifurto|"
    r"irrigazione|pozzo|asciugatrice|piano cottura|pompa di calore|canna fumaria|tetto|cancello|portone|pompa|piscina|acquario|"
    r"lavatrice)\b")


_CASA = re.compile(r"\b(casa|sensor[ei]|dispositivi|apparecchi|impianto)\b")


def carica(percorso):
    """Lista di schede; un file assente o illeggibile vale come nessuna scheda."""
    try:
        with open(percorso, encoding="utf-8") as f:
            return json.load(f)["schede"]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def controlla(schede):
    """Errori di compilazione, in chiaro. Una frase senza origine o senza data non e' una conoscenza."""
    e, visti = [], set()
    for s in schede:
        k = s.get("id", "?")
        if k in visti: e.append(k + ": doppia")
        visti.add(k)
        for campo in ("id", "nome", "parole", "funzione", "dipende"):
            if not s.get(campo): e.append("%s: manca %s" % (k, campo))
        for campo in ("funzione", "segnali", "relazioni", "esclusioni"):
            for a in s.get(campo, ()):
                if a.get("origine") not in ORIGINI: e.append("%s/%s: origine %r" % (k, campo, a.get("origine")))
                try: date.fromisoformat(a.get("verificato", ""))
                except ValueError: e.append("%s/%s: data %r" % (k, campo, a.get("verificato")))
                if not a.get("testo"): e.append("%s/%s: testo vuoto" % (k, campo))
                if "fatti" in a: e += ["%s/%s: %s" % (k, campo, x) for x in fatti.controlla(a["fatti"], a.get("testo") or "")]
        e += ["%s: livello %r" % (k, a.get("livello")) for a in s.get("segnali", ()) if a.get("livello") not in LIVELLI]
        e += ["%s: riscontro incompleto" % k for a in s.get("riscontri", ()) if not (a.get("entita") and a.get("che"))]
        e += ["%s: %s" % (k, x) for v in s.get("misure", ()) for x in disponibilita.controlla(v)]
        e += ["%s: legame %r" % (k, a.get("tipo")) for a in s.get("relazioni", ()) if a.get("tipo") not in LEGAMI]
    return e


def cambiata(s, stati):
    """Perche' la scheda non e' piu' sicura, o None. "Non raggiungibile" non e' un cambio d'impianto."""
    if s.get("sospesa"):
        return s["sospesa"]
    for eid, era in (s.get("dipende") or {}).items():
        e = stati.get(eid)
        if e is None:
            return "%s non c'e' piu'" % era["nome"]
        a = e.get("attributes") or {}
        if a.get("friendly_name") != era["nome"]:
            return "%s ha cambiato nome" % era["nome"]
        if era.get("unita") and e.get("state") not in ("unavailable", "unknown") and a.get("unit_of_measurement") != era["unita"]:
            return "%s ha cambiato unita' di misura" % era["nome"]
    return None


def _data(iso):
    return date.fromisoformat(iso).strftime("%d/%m/%Y")


def _fonte(voci):
    """L'origine piu' frequente si scrive una volta in cima; le frasi che ne hanno un'altra la portano accanto."""
    c = [(a["origine"], a["verificato"]) for a in voci]
    return max(c, key=c.count)


def fermata(r, stati, adesso):
    """(codice, ora) di quando l'apparecchio si e' fermato: NOTA, NON_NOTA o IN_MOVIMENTO. Il suo stato non lo dice: durante una pausa resta
    "in funzione" e si ferma solo il conto dei minuti."""
    f = r["fermata"]
    s, c = stati.get(f["stato"]) or {}, stati.get(f["conteggio"]) or {}
    t = _ora(c.get("last_changed"))
    minuti = _num(c.get("state"))
    if s.get("state") not in f["in_funzione"] or not minuti or t is None or _avvio(stati) is None or t - _avvio(stati) < RIAVVIO:
        return "NON_NOTA", None
    if (adesso - t).total_seconds() < 100:
        return "IN_MOVIMENTO", None
    return "NOTA", t


def _avvio(stati):
    t = [x for x in (_ora(e.get("last_changed")) for e in stati.values()) if x]
    return min(t) if t else None


def valuta(r, stati, adesso=None):
    """Quando e' successo davvero, letto adesso da Home Assistant, e che cosa se ne puo' concludere: un codice (chiavi di schede_it.ESITI,
    piu' DISATTIVATA e SOLO_ULTIMA) e i dati che lo spiegano, nessuna frase. Un evento che manca esclude una causa solo se il registro si
    legge, era attivo prima della fermata e l'ora della fermata si conosce."""
    adesso = adesso or datetime.now().astimezone()
    e = stati.get(r["entita"]) or {}
    a = e.get("attributes") or {}
    t, da = _ora(a.get("last_triggered")), _ora(e.get("last_changed"))
    v = {"che": r["che"], "causa": r.get("causa")}
    if e.get("state") not in ("on", "off") or t is None:
        return dict(v, esito="NON_LEGGIBILE")
    v["ultima"] = _quando(t, adesso)
    if e["state"] == "off":
        return dict(v, esito="DISATTIVATA")
    if not r.get("fermata"):
        return dict(v, esito="SOLO_ULTIMA")
    v["fermata"], ferma = fermata(r, stati, adesso)
    if ferma:
        v["ferma_dalle"] = _quando(ferma, adesso)
        inizio, fine = ferma - timedelta(seconds=30), ferma + timedelta(seconds=90)
    if ferma and inizio <= t <= fine or 0 <= (adesso - t).total_seconds() < 120:
        return dict(v, esito="CAUSA", in_corso=r.get("in_corso") if a.get("current") else None)
    if not ferma:
        return dict(v, esito="NIENTE_DA_SPIEGARE" if v["fermata"] == "IN_MOVIMENTO" else "FERMATA_NON_NOTA")
    if t > fine:
        return dict(v, esito="DOPO")
    if da is None or da > inizio or _avvio(stati) > inizio:
        return dict(v, esito="NON_COPERTO")
    return dict(v, esito="ESCLUSA")


def riscontro(r, stati, adesso=None):
    return schede_it.riscontro(valuta(r, stati, adesso))


def rendi(s, intera=True, stati=None):
    voci = s["funzione"] + s.get("esclusioni", []) + (s.get("segnali", []) + s.get("relazioni", []) if intera else [])
    comune = _fonte(voci)

    def t(a):
        return a["testo"] + ("" if (a["origine"], a["verificato"]) == comune else " [%s, %s]" % (ORIGINI[a["origine"]], _data(a["verificato"])))
    r = ["- %s (%s, verificato il %s)" % (s["nome"], ORIGINI[comune[0]], _data(comune[1])),
         "  Che cos'e': " + " ".join(t(a) for a in s["funzione"])]
    if intera:
        r += ["  %s: %s" % (LIVELLI[a["livello"]].capitalize(), t(a)) for a in s.get("segnali", ())]
        r += ["  Legame, %s %s: %s" % (LEGAMI[a["tipo"]], a["con"], t(a)) for a in s.get("relazioni", ())]
    r += ["  Nessun legame con %s: %s" % (a["con"], t(a)) for a in s.get("esclusioni", ())]
    r += ["  Riscontro, " + riscontro(x, stati) for x in s.get("riscontri", ()) if stati is not None]
    manca = schede_it.disponibilita([(v, disponibilita.codice(v, stati or {})) for v in s.get("misure", ()) if stati is not None or not v["euri"]])
    if manca:
        r.append("  Dati che non arrivano: " + manca)
    if s.get("non_noto"):
        r.append("  Non noto: " + "; ".join(s["non_noto"]))
    if intera and s.get("storico"):
        r.append("  Storico: " + s["storico"])
    return "\n".join(r)


_COM_ERA = re.compile(r"\b(?:com'era|com'erano|come era(?:no)?|come (?:funzionava|si comportava|lavorava)\w*|(?:funzionava|faceva|era fatt\w+|era impostat\w+)\b.*\bprima|"
                      r"prima (?:del|della|che) (?:\w+ )?(?:cambi\w+|modific\w+|fosse)|(?:vecchia|precedente) (?:versione|configurazione|scheda|impostazione))\b")


def rendi_scaduta(s, motivo, storia=False):
    """La conoscenza sospesa non arriva al modello: solo che e' sospesa e perche'. La storia resta nella scheda e si legge se
    qualcuno chiede com'era prima."""
    fino = max(a["verificato"] for a in s["funzione"])
    r = "- %s: %s. Com'e' fatto e come si comporta adesso non e' noto finche' non viene ricontrollato" % (s["nome"], motivo)
    if storia:
        return r + ". Com'era fino al %s: \u00ab%s\u00bb" % (_data(fino), " ".join(a["testo"] for a in s["funzione"] + s.get("esclusioni", [])))
    return r + "; quello che di solito fanno cose con questo nome non dice com'e' questa. La descrizione valida fino al %s e' conservata, e si puo' " \
               "avere chiedendo com'era prima." % _data(fino)


def fonte(s, motivo=None):
    """Da dove viene cio' che si sa, senza il contenuto."""
    voci = s["funzione"] + s.get("esclusioni", []) + s.get("segnali", []) + s.get("relazioni", [])
    o, d = _fonte(voci)
    return "- %s: scheda dell'impianto, %s, verificata il %s%s" % (s["nome"], {"configurazione": "ricavata leggendo la configurazione di Home Assistant"}.get(o, ORIGINI[o]),
                                                                  _data(d), "; adesso sospesa, perche' %s: l'ha notato un controllo automatico della configurazione, non l'ha detto una persona" % motivo if motivo else "")


_FERMA = re.compile(r"\b(?:ferm\w+|blocc\w+|interrott\w+|in pausa|spent[oa])\b")


def _tocca(a, low):
    return bool(a.get("bersaglio") and re.search(r"\b(?:%s)\b" % a["bersaglio"], low))


def proprio_su(testo, trovate):
    """I legami, positivi e negativi alla pari, fra le cose nominate nella domanda: vanno detti per primi."""
    low = pulisci(testo)
    return ["- Sulla domanda: %s e %s, %s: %s" % (s["nome"], a["con"], c, a["testo"]) for s in trovate
            for c, voci in (("NESSUN legame", s.get("esclusioni", ())), ("legame", s.get("relazioni", ()))) for a in voci if _tocca(a, low)]


def conclusioni(testo, trovate, stati):
    """Se si parla di una fermata, quello che il registro permette di concludere va detto per primo."""
    if not _FERMA.search(pulisci(testo)):
        return []
    x = [schede_it.conclusione(valuta(r, stati)) for s in trovate for r in s.get("riscontri", ()) if r.get("fermata")]
    return ["- Sulla domanda, dal registro: " + c for c in x if c]


def nominate(testo, schede):
    low, v = pulisci(testo), []
    for s in schede:
        m = re.search(r"\b(?:%s)\b" % "|".join(s["parole"]), low)
        if m:
            v.append((m.start(), s))
    return [s for _, s in sorted(v, key=lambda x: x[0])]


def scoperte(testo, trovate):
    """Parti di casa nominate di cui non esiste una scheda."""
    low = pulisci(testo)
    for s in trovate:
        for x in ["|".join(s["parole"])] + [a["bersaglio"] for a in s.get("esclusioni", ()) if a.get("bersaglio")]:
            low = re.sub(r"\b(?:%s)\b" % x, " ", low)
    return list(dict.fromkeys(m.group(1) for m in _PARTI.finditer(low)))[:3]


def blocco(testo, stati, schede, ragiona=False, prima=(), ricordo=False):
    """{"schede": [id], "blocco_schede": testo o None}. Senza ragionamento basta la definizione della cosa nominata;
    se si ragiona arrivano anche segnali e legami; se non e' nominato niente, i legami conosciuti fra le cose di casa."""
    st = {e.get("entity_id"): e for e in stati}
    v = nominate(testo, schede)
    if (ragiona or ricordo) and not v and prima:   # "quindi e' scattato il salvavita?", "e chi te l'ha detto?": vale cio' di cui si parlava
        v = nominate(prima[-1], schede)
    v = v[:MAX_SCHEDE if ragiona else 1]
    motivi = {s["id"]: cambiata(s, st) for s in v}
    fonti = {"fonti": "\n".join(fonte(s, motivi[s["id"]]) for s in v) or None, "nomi": [s["nome"] for s in v], "parole": [p for s in v for p in s["parole"]]}
    if ricordo:            # si chiede che cosa ci si e' detti: la conoscenza tecnica resta fuori, se ne dice solo l'origine
        return dict(fonti, schede=[s["id"] for s in v], senza_scheda=[], blocco_schede=None, scadute=[], blocco_scadute=None)
    storia = bool(_COM_ERA.search(testo.lower().replace("\u2019", "'")))
    scadute = [rendi_scaduta(s, motivi[s["id"]], storia) for s in v if motivi[s["id"]]]
    valide = [s for s in v if not motivi[s["id"]]]
    righe = proprio_su(testo, valide) + conclusioni(testo, valide, st) + [rendi(s, ragiona, st) for s in valide]
    senza = scoperte(testo, v) if ragiona else []
    if ragiona and not v and not senza and _CASA.search(pulisci(testo)):
        righe = ["- %s %s %s: %s" % (s["nome"], LEGAMI[a["tipo"]], a["con"], a["testo"])
                 for s in schede if not cambiata(s, st) for a in s.get("relazioni", ())[:2]][:12]
        v = [s for s in schede if s.get("relazioni")] if righe else []
    if senza:
        righe.append("- Senza scheda: %s. Com'e' fatto in questa casa non e' noto; si sa solo come funziona di solito, in generale."
                     % ", ".join(senza))
    return {**fonti, "schede": [s["id"] for s in v], "senza_scheda": senza, "blocco_schede": "\n".join(righe) or None,
            "scadute": [k for k, m in motivi.items() if m], "blocco_scadute": "\n".join(scadute) or None}


PERCORSO = os.environ.get("EURI_SCHEDE", os.path.join(os.path.dirname(os.environ.get("EURI_CASA", "")) or ".", "schede.json"))
