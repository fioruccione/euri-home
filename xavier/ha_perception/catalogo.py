"""Catalogo degli oggetti di casa: sta fuori dal modello. Il codice riconosce di quali oggetti parla la
persona e prepara poche righe con i soli valori che servono. Nessuna rete: riceve gli stati gia' letti.

Gli oggetti si dichiarano a mano in casa.json (home_assistant.oggetti): i nomi di Home Assistant ingannano
(doppioni moltiplicati per 10, codici senza significato), quindi non si deducono."""
import re, unicodedata
from datetime import datetime, timedelta

import disponibilita, schede_it, unita

MAX_OGGETTI = 3
ASSENTE = ("unavailable", "unknown", None, "")
RIAVVIO = timedelta(minutes=5)      # cambi cosi' vicini all'avvio di HA sono l'avvio, non la persona

# "e da quanto e' acceso?": frase fatta solo di parole che non nominano nulla -> vale l'oggetto di prima
_VUOTE = set("""e ed ma da a di in il lo la li le i un una quanto quanta quanti quando tempo adesso ora consuma consumano
consumando sta stanno acceso accesa accesi accese spento spenta spenti spente manca finire finito finita ancora watt
invece sempre funziona chiuso chiusa aperto aperta ha che ora ore stato come va corrente scarica carica attivo attiva
quindi proprio allora dimmi oggi ce c alla fine mancano minuti secondo te bene tutto ok""".split())
_ELENCO = re.compile(r"\b(che|quali|cosa|quanti)\b.*\b(sensor[ei]|dispositivi|apparecchi)\b|"
                     r"\b(cosa|che cosa)\b.*\b(vedi|vedere|leggi|leggere|controlli|controllare)\b.*\b(casa|home assistant)\b")


def pulisci(t):
    t = unicodedata.normalize("NFD", (t or "").lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", t).split())


def _nominati(low, oggetti):
    v = []
    for o in oggetti:
        m = re.search(r"\b(?:%s)\b" % "|".join(o["parole"]), low)
        if m:
            v.append((m.start(), o))
    return [o for _, o in sorted(v, key=lambda x: x[0])][:MAX_OGGETTI]


def trova(testo, oggetti, prima=()):
    """Oggetti di cui si parla; ``prima`` = messaggi precedenti della persona, dal piu' vecchio."""
    low = pulisci(testo)
    v = _nominati(low, oggetti)
    if v or not low or not prima or not set(low.split()) <= _VUOTE:
        return v
    return trova(prima[-1], oggetti, prima[:-1])


def chiede_elenco(testo):
    return bool(_ELENCO.search(pulisci(testo)))


def _ora(iso):
    """Orario di HA -> ora locale. Senza fuso e' gia' locale (le ultime immagini delle telecamere)."""
    try:
        s = re.sub(r"\.\d+", "", iso).replace("Z", "+00:00")
        return datetime.fromisoformat(s).astimezone()
    except (TypeError, ValueError):
        return None


def _quando(t, adesso):
    g = (adesso.date() - t.date()).days
    return "%s %s" % (t.strftime("%H:%M"), {0: "di oggi", 1: "di ieri", -1: "di domani"}.get(g, "del " + t.strftime("%d/%m")))


def _num(s):
    try:
        v = float(s)
    except (TypeError, ValueError):
        return None
    return v if v == v and abs(v) != float("inf") else None


_COPPIE = {"interruttore": ("acceso", "spento"), "accesa": ("accesa", "spenta"), "porta": ("aperto", "chiuso"),
           "rele": ("con corrente", "senza corrente"), "si_no": ("si'", "no"), "persona": ("a casa", "fuori")}
_MISURE = {"temperatura": ("%.1f °C", 1), "umidita": ("%.0f%%", 1), "percentuale": ("%.0f%%", 1),
           "minuti": ("%.0f minuti", 1), "conto": ("%.0f", 1), "portata": ("%.2f m³/h", 1), "velocita": ("%.0f KiB/s", 1)}


class Lettore(object):
    def __init__(self, stati, adesso=None):
        self.st = {e.get("entity_id"): e for e in stati}
        self.adesso = adesso or datetime.now().astimezone()
        t = [x for x in (_ora(e.get("last_changed")) for e in stati) if x]
        self.avvio = min(t) if t else None

    def _val(self, eid):
        v = (self.st.get(eid) or {}).get("state")
        return None if v in ASSENTE else v

    def _da(self, eid):
        """HA segna un cambio anche quando si riavvia o un apparecchio si ricollega: e' solo un minimo."""
        t = _ora((self.st.get(eid) or {}).get("last_changed"))
        if not t:
            return ""
        prima = self.avvio and t - self.avvio < RIAVVIO
        return " (almeno dalle %s%s)" % (_quando(t, self.adesso), ", prima non si sa" if prima else "")

    def voce(self, v):
        nome, eid, tipo = v["nome"], v["entita"], v["tipo"]
        if v.get("se_acceso") and self._val(v["se_acceso"]) != "on":
            return None                         # i minuti rimasti di una lavatrice spenta non significano nulla
        if any(self._val(x) not in ok for x, ok in (v.get("se_stato") or {}).items()):
            return None                         # a macchina ferma i minuti sono la durata del programma, non il tempo che manca
        s = self._val(eid)
        if tipo == "movimento":                 # vale l'ora dell'immagine, non l'ultimo cambio del sensore
            if s is None:
                return "%s: non disponibile" % nome
            if s == "on":
                return "%s: movimento IN CORSO" % nome
            t = _ora(self._val(v.get("immagine")))
            return "%s: %s" % (nome, "ultimo movimento registrato alle " + _quando(t, self.adesso) if t
                               else "nessun orario di movimento registrato")
        if s is None:
            return "%s: non disponibile" % nome
        if tipo in _COPPIE:
            si, no = _COPPIE[tipo]
            if s not in ("on", "off", "home", "not_home"):
                return "%s: fuori" % nome if tipo == "persona" else "%s: %s" % (nome, s)
            return "%s: %s%s" % (nome, si if s in ("on", "home") else no, "" if tipo in ("persona", "si_no") else self._da(eid))
        if tipo == "orario":
            t = _ora(s)
            return "%s: %s" % (nome, _quando(t, self.adesso) if t else "non disponibile")
        if tipo == "testo":
            return "%s: %s" % (nome, (v.get("parole") or {}).get(s) or " ".join(s.split())[:60])
        n = _num(s)
        if n is None:
            return "%s: non disponibile" % nome
        u = (self.st[eid].get("attributes") or {}).get("unit_of_measurement")
        w = n = unita.watt(n, u) if tipo == "potenza" else unita.misura(tipo, n, u)
        if n is None:
            return "%s: dato non utilizzabile, il sensore misura in %s" % (nome, u)
        if tipo == "potenza":
            fermo = " (in attesa: ha corrente ma non sta lavorando)" if 0 < w < v.get("attesa_sotto_w", 0) else ""
            return "%s: %.0f W%s" % (nome, w, fermo)
        f, k = _MISURE[tipo]
        return "%s: %s" % (nome, (f % (n * k)).replace(".", ","))

    def gruppo(self, g):
        si, no, via = [], [], []
        for nome, eid in g["membri"]:
            s = self._val(eid)
            (via if s is None else no if s in ("off", "standby", "idle") else si).append(nome)
        a, b = g.get("parole_stato", ("accese", "spente"))
        return "; ".join(["%s: %s" % (a, ", ".join(si) or "nessun elemento")] + (["%s: %s" % (b, ", ".join(no))] if no else [])
                         + (["non raggiungibili: %s" % ", ".join(via)] if via else []))

    def riga(self, o):
        e = [v["entita"] for v in o.get("voci", [])]
        if e and all(self._val(x) is None for x in e):
            return "- %s: non raggiungibile adesso, non si sa se e' acceso o spento" % o["nome"] + (
                "; Nota: " + o["nota"] if o.get("nota") else "")
        r = [x for x in (self.voce(v) for v in o.get("voci", [])) if x]
        if o.get("gruppo"):
            r.append(self.gruppo(o["gruppo"]))
        # "misure" dice dove si ferma ogni dato; il vecchio "non_misurato" e' solo un elenco di nomi e non prova che il dato non esista
        voci = o.get("misure") or [disponibilita.da_nome(x) for x in o.get("non_misurato", ())]
        manca = schede_it.disponibilita([(v, disponibilita.codice(v, self.st)) for v in voci])
        if manca:
            r.append("Dati che non arrivano: " + manca)
        if o.get("nota"):
            r.append("Nota: " + o["nota"])
        return "- %s: %s" % (o["nome"], "; ".join(r))


def blocco(testo, stati, oggetti, prima=(), adesso=None, richiesta=None):
    """{"oggetti": [nomi], "blocco": righe per il modello o None}, piu' "elenco" se si chiede che cosa si puo' leggere.
    ``richiesta`` = come euri-mem ha capito il messaggio; se non lo dice (None) decide la forma della frase."""
    v = trova(testo, oggetti, prima)
    if v:
        let = Lettore(stati, adesso)
        return {"oggetti": [o["nome"] for o in v], "blocco": "\n".join(let.riga(o) for o in v)}
    if richiesta == "inventario" or richiesta is None and chiede_elenco(testo):
        return {"oggetti": [], "blocco": None, "elenco": [o["nome"] for o in oggetti], "insieme": insieme(stati)}
    return {"oggetti": [], "blocco": None}


def insieme(stati):
    """Che cos'altro si legge davvero in questa casa, oltre agli oggetti dichiarati."""
    classi, clima = set(), False
    for e in stati:
        a, eid = e.get("attributes") or {}, e.get("entity_id") or ""
        if e.get("state") in ASSENTE and not eid.startswith("climate."):
            continue
        clima = clima or eid.startswith("climate.")
        if eid.startswith("sensor."):
            classi.add(a.get("device_class"))
    return [n for n, c_e in (("temperature", clima or "temperature" in classi), ("riscaldamento", clima),
                             ("energia elettrica", bool(classi & {"power", "energy"})), ("gas", "gas" in classi)) if c_e]


def entita(oggetti):
    r = set()
    for o in oggetti:
        for v in o.get("voci", []):
            r |= {v["entita"], v.get("immagine"), v.get("se_acceso")}
        r |= {e for _, e in (o.get("gruppo") or {}).get("membri", [])}
    return r - {None}
