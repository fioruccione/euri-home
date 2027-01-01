"""M3 — dai turni della persona ai fatti candidati. Il modello propone, il codice decide.

Nessun accesso a rete, archivio o Home Assistant: qui ci sono il testo da dare al modello, lo
schema della risposta e i controlli. Un candidato passa solo se:

- cita parola per parola un turno **della persona** (le risposte di Euri sono contesto, mai prova);
- non e' una domanda, una battuta, uno stato del momento, una misura o un segreto;
- se e' un programma, ha un giorno preciso, non passato e coerente con le parole della persona;
- nomi e numeri del fatto sono scritti dalla persona o ricavati dal calendario, non aggiunti.

Cio' che passa resta ``probable`` e da verificare: diventa certo solo con la conferma della persona.

Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import datetime as _dt
import re
import unicodedata
from dataclasses import dataclass, field

from .contracts import Turn
from .evidence import quote_is_supported

DUREVOLI = ("identita", "relazione", "preferenza", "abitudine", "casa", "impianto", "ricorrenza", "possesso")
PASSEGGERI = ("programma", "momento", "evento", "battuta", "opinione_su_euri", "altro")
DELICATI = ("salute",)
SOGGETTI = ("chi_scrive", "famiglia", "casa", "altra_persona", "euri")

SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["fatti"],
    "properties": {"fatti": {"type": "array", "maxItems": 12, "items": {
        "type": "object", "additionalProperties": False,
        "required": ["turno", "citazione", "tipo", "soggetto", "fatto", "giorno", "ora", "durata", "corregge"],
        "properties": {
            "turno": {"type": "integer"},
            "citazione": {"type": "string", "maxLength": 300},
            "tipo": {"type": "string", "enum": list(DUREVOLI + PASSEGGERI + DELICATI)},
            "soggetto": {"type": "string", "enum": list(SOGGETTI)},
            "fatto": {"type": "string", "maxLength": 200},
            "giorno": {"type": "string", "maxLength": 10},
            "ora": {"type": "string", "maxLength": 5},
            "durata": {"type": "string", "enum": ["giorni", "mesi", "anni"]},
            "corregge": {"type": "string", "maxLength": 200}}}}}}

ISTRUZIONI = """Leggi una conversazione tra {nome} ed Euri, l'assistente di casa. Elenca le informazioni che {nome} dice di se', della famiglia o della casa.
Regole:
- Usa solo le righe di {nome}. Le righe di Euri servono a capire il discorso, non sono una fonte.
- "turno" e' il numero della riga di {nome}; "citazione" e' un pezzo di quella riga copiato lettera per lettera, errori compresi.
- "fatto" e' una frase breve in terza persona che si capisce da sola anche tra un anno. Non aggiungere nulla che non sia detto. Niente "oggi" o "domani": se serve usa la data.
- "tipo": identita, relazione, preferenza, abitudine, casa, impianto, ricorrenza (compleanni, onomastici), possesso = cose che resteranno vere. programma (un impegno di un giorno), momento (come sta o cosa succede adesso), evento (una cosa successa una volta, un ringraziamento), battuta (scherzi, ironia, esagerazioni), opinione_su_euri, altro (film, notizie, cose che non riguardano persone o casa) = cose passeggere. salute = malattie, allergie, farmaci, di chiunque.
- "giorno": solo per un programma, la data AAAA-MM-GG calcolata dalla data della riga; se il giorno non si capisce, "". "ora": HH:MM se e' detta (le otto di sera = 20:00), altrimenti "". Nel "fatto" di un programma non ripetere data e ora.
- "soggetto": chi_scrive, famiglia, casa, altra_persona, euri.
- "durata": per quanto restera' vero. giorni = tra due settimane probabilmente non lo e' piu' (cibo in casa, un guasto in riparazione, ospiti, una vacanza); mesi; anni.
- "corregge": se la riga corregge qualcosa detto prima, scrivi cosa era sbagliato; altrimenti "".
- Una sola informazione per voce: se una riga ne contiene due, fai due voci, ognuna con la sua citazione.
- Per compleanni e onomastici scrivi giorno e mese, senza anno.
- Domande, saluti e comandi non sono informazioni. Se non c'e' nulla, lista vuota.
Rispondi solo in JSON."""


@dataclass(frozen=True)
class Esito:
    accettato: bool
    motivo: str
    fatto: str
    tipo: str
    soggetto: str
    citazione: str
    turno: Turn | None
    corregge: str = ""
    altre_prove: tuple = field(default_factory=tuple)
    giorno: str = ""                        # solo per un impegno: AAAA-MM-GG, controllato dal codice
    ora: str = ""                           # HH:MM, se detta
    sostituisce: "Esito | None" = None      # il fatto precedente che la persona ha corretto


def _piano(t: str) -> str:
    t = unicodedata.normalize("NFD", (t or "").replace("’", "'").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


_SILENZIO = 2 * 3600.0         # dopo due ore senza messaggi si torna a pensare al titolare del profilo


def altri_autori(turni: list[Turn], nome: str, famiglia: tuple = ()) -> dict[str, str]:
    """Turni che sul profilo di ``nome`` ha scritto qualcun altro: {ref: chi}.

    Vale da «io sono Saverio» fino a «sono Silvio», a un'altra conversazione o a un lungo silenzio.
    Si riconoscono i nomi di casa e «mi chiamo ...»; chi scrive senza presentarsi non si puo' riconoscere."""
    casa = {_piano(n): n for n in (*famiglia, nome)}
    nomi = "|".join(sorted(map(re.escape, casa), key=len, reverse=True))
    presenta = re.compile(rf"(?:^|[.,;:!?)]\s*|\b(?:io|ciao|euri|qui|ora|adesso)\s+)sono (?:di nuovo |ancora |sempre )?({nomi})\b"
                          rf"(?!\s+(?:e|che|a)\b)|(?<!non )\bmi chiamo (\w+)")
    out: dict[str, str] = {}; chi = None; prima = None
    for t in turni:
        if t.role != "user":
            continue
        if prima is None or t.conversation_id != prima.conversation_id or t.observed_at - prima.observed_at > _SILENZIO:
            chi = None
        prima = t
        for m in presenta.finditer(_piano(t.raw_text)):
            n = m.group(1) or m.group(2)
            chi = None if n == _piano(nome) else casa.get(n, n.capitalize())
        if chi:
            out[t.ref] = chi
    return out


def messaggi_per_modello(turni: list[Turn], nome: str, altri: dict | None = None) -> list[dict]:
    """Una conversazione. Le righe della persona sono numerate; quelle di Euri accorciate e senza numero,
    e senza numero anche quelle scritte da un altro (``altri``): contesto, non fonte."""
    altri = altri or {}
    righe = []
    for i, t in enumerate(turni):
        testo = " ".join((t.raw_text or "").split())
        if t.ref in altri:
            righe.append(f"{altri[t.ref]} (non è {nome}): {testo[:200]}")
        elif t.role == "user":
            ora = _dt.datetime.fromtimestamp(t.observed_at).strftime("%d/%m/%Y %H:%M")
            righe.append(f"[{i}] {nome} ({ora}): {testo[:1500]}")
        else:
            righe.append(f"Euri: {testo[:200]}")
    return [{"role": "system", "content": ISTRUZIONI.format(nome=nome)},
            {"role": "user", "content": "\n".join(righe)}]


_RE_MISURA = re.compile(r"\d\s*(°|gradi|k?w\b|kwh|watt|%|percento)", re.I)
_RE_TEMPO = re.compile(r"\b(oggi|domani|dopodomani|ieri|stasera|stamattina|stanotte|adesso|ora|al momento|"
                       r"in questo momento|quest[ao] (?:mattina|sera|notte|pomeriggio))\b", re.I)
_RE_SEGRETO = re.compile(r"\b(password|passphrase|pin|codice fiscale|combinazione|iban|token|"
                         r"numero (?:di |della )?carta|credenzial\w*)\b", re.I)
_RE_CODICE = re.compile(r"\bcodic[ei]\b[^.!?]{0,30}?(?:è|e'|:|=)\s*\d[\d .-]{2,}|\b(?:allarme|cassaforte|antifurto|lucchetto)\b[^.!?]{0,30}?\d[\d .-]{2,}", re.I | re.S)
_RE_SENSORE = re.compile(r"\b(?:canale|channel|sensore|entit[aà])\s*\d+\b|\bsensor\.\w+", re.I)
_RE_INCERTO = re.compile(r"\bnon (?:mi )?(?:ricord\w+|so|sa|sapp\w+|(?:è|e'|sono) sicur\w+)\b", re.I)
_RE_PARENTELA = re.compile(r"\b(mogli\w*|marit\w+|figli\w*|famigli\w+|fratell\w+|sorell\w+|padre|madre|genitor\w+)\b", re.I)
_RE_SALUTE = re.compile(r"\b(allergi\w+|intolleran\w+|malatt\w+|farmac\w+|medicin\w+|diabet\w+|terapi\w+|"
                        r"pressione alta|depress\w+|gravidanz\w+|incinta)\b", re.I)
_RE_SCADE = re.compile(r"\b(avanz[oi] (?:di|del|della|dei)|(?:in|nel) frigo|in quest[ie] (?:giorni|settiman\w+|periodo)|"
                       r"quest[ao] (?:settimana|mese)|per (?:ora|adesso|il momento)|temporaneamente|provvisori\w+)\b", re.I)
_RE_IPOTESI = re.compile(r"\b(se (?:avessi|fossi|potessi|sapessi|riesco)|magari|forse|vorrei|mi piacerebbe)\b", re.I)
_MESI = ("gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre",
         "ottobre", "novembre", "dicembre")
_GIORNI = ("lunedi", "martedi", "mercoledi", "giovedi", "venerdi", "sabato", "domenica")
_COMUNI = frozenset(_MESI + _GIORNI + ("euri",))


def _frase_di(citazione: str, testo: str) -> str:
    """La frase in cui finisce la citazione: «sai che…? lo prendo sempre amaro» e' un'affermazione."""
    p = " ".join(testo.split()); i = p.lower().find(" ".join(citazione.split()).lower())
    if i < 0:
        return p
    fine = re.search(r"[.!?\n]", p[i + max(0, len(citazione) - 1):])
    tratto = p[i:] if not fine else p[i:i + max(0, len(citazione) - 1) + fine.end()]
    return [x for x in re.split(r"(?<=[.!?])\s+", tratto) if x.strip()][-1]


def _date_ricavabili(testo: str, quando: float) -> set[str]:
    """Numeri e mesi che il calendario ricava dalle parole di tempo di quel turno."""
    g = _dt.datetime.fromtimestamp(quando).date(); out: set[str] = set()
    for parola, k in (("dopodomani", 2), ("domani", 1), ("oggi", 0), ("stasera", 0), ("ieri", -1)):
        if re.search(rf"\b{parola}\b", testo, re.I):
            d = g + _dt.timedelta(k)
            out |= {str(d.day), str(d.year), _MESI[d.month - 1]}
    return out


def giorno_impegno(giorno: str, testo: str, quando: float) -> _dt.date | None:
    """Il giorno proposto dal modello, se sta in piedi: non prima del messaggio, entro un anno, e d'accordo con «domani» o
    «sabato» quando la persona li ha scritti. Altrimenti None: un impegno nel giorno sbagliato e' peggio di nessun impegno."""
    try:
        g = _dt.date.fromisoformat(giorno)
    except ValueError:
        return None
    detto = _dt.datetime.fromtimestamp(quando).date()
    if not 0 <= (g - detto).days <= 366:
        return None
    p = _piano(testo)
    vicini = [k for parola, k in (("dopodomani", 2), ("domani", 1), ("oggi", 0), ("stasera", 0)) if re.search(rf"\b{parola}\b", p)]
    settimana = [i for i, n in enumerate(_GIORNI) if re.search(rf"\b{n}\b", p)]
    if (vicini or settimana) and (g - detto).days not in vicini and g.weekday() not in settimana:
        return None
    return g


_FESTE = {(12, 24): "natale", (12, 25): "natale", (12, 31): "capodanno san silvestro", (1, 1): "capodanno", (1, 6): "epifania befana", (8, 15): "ferragosto"}
_ORE = "dodici una due tre quattro cinque sei sette otto nove dieci undici".split()


def _ora(ora: str, detto: str) -> str:
    """L'ora proposta, solo se la persona l'ha detta: senza questo controllo il modello ci mette quella del messaggio."""
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", ora or ""):
        return ""
    h = int(ora[:2]); p = _piano(detto)
    dette = {int(n) for n in re.findall(r"\d+", p)} | {12 if i == 0 else i for i, n in enumerate(_ORE) if re.search(rf"\ball?[e']? ?{n}\b|\bore {n}\b", p)}
    dette |= {12} if "mezzogiorno" in p else {0} if "mezzanotte" in p else set()
    return ora if h in dette or h - 12 in dette else ""


def _aggiunte(fatto: str, detto: str, noti: set[str]) -> list[str]:
    """Nomi propri e numeri del fatto che la persona non ha scritto."""
    d = set(re.findall(r"\w+", _piano(detto))) | set(re.findall(r"\d+", detto)) | {_piano(n) for n in noti} | _COMUNI
    out = []
    for m in re.finditer(r"\w+", fatto):
        p = m.group(0); nome = p[0].isupper() and m.start() > 0
        if (nome or any(c.isdigit() for c in p)) and _piano(p) not in d:
            out.append(p)
    return out


def controlla(proposte, turni: list[Turn], *, attore: str, nome: str, famiglia: tuple = (),
              altri: dict | None = None) -> list[Esito]:
    altri = altri or {}
    esiti: list[Esito] = []
    famiglia = tuple(n for n in famiglia if _piano(n) != _piano(nome))     # gli altri, non chi scrive
    detto_tutto = " ".join(t.raw_text or "" for t in turni if t.role == "user" and t.actor == attore
                          and t.ref not in altri)
    for p in proposte if isinstance(proposte, list) else []:
        if not isinstance(p, dict):
            continue
        i = p.get("turno"); t = turni[i] if isinstance(i, int) and 0 <= i < len(turni) else None
        fatto = " ".join(str(p.get("fatto") or "").split()); cit = str(p.get("citazione") or "").strip()
        tipo, sogg = str(p.get("tipo")), str(p.get("soggetto"))

        def esito(ok, motivo):
            esiti.append(Esito(ok, motivo, fatto, tipo, sogg, cit, t, str(p.get("corregge") or "").strip()))

        if t is None or t.role != "user" or t.actor != attore or not t.trusted:
            esito(False, "non è una tua frase"); continue
        if t.ref in altri:
            esito(False, f"l'ha scritto {altri[t.ref]}, non tu"); continue
        if not fatto or not quote_is_supported(cit, t.raw_text):
            esito(False, "la citazione non è nel tuo messaggio"); continue
        if any(r.search(x) for r in (_RE_SEGRETO, _RE_CODICE) for x in (t.raw_text, fatto)):
            esito(False, "riguarda un segreto"); continue
        if tipo in DELICATI or _RE_SALUTE.search(fatto) or _RE_SALUTE.search(cit):
            esito(False, "salute: si salva solo se lo chiede l'interessato"); continue
        if "?" in _frase_di(cit, t.raw_text):
            esito(False, "era una domanda"); continue
        giorno = giorno_impegno(str(p.get("giorno") or ""), _frase_di(cit, t.raw_text), t.observed_at) if tipo == "programma" else None
        if tipo not in DUREVOLI and not giorno:
            esito(False, {"programma": "programma senza un giorno sicuro", "momento": "vale solo in quel momento",
                          "battuta": "battuta", "evento": "successo una volta",
                          "altro": "non riguarda la casa o la famiglia", "opinione_su_euri": "commento su Euri"}.get(tipo, "tipo sconosciuto"))
            continue
        if sogg == "euri":
            esito(False, "riguarda Euri, non la casa"); continue
        if _RE_IPOTESI.search(_frase_di(cit, t.raw_text)):
            esito(False, "ipotesi, non un fatto"); continue
        if _RE_MISURA.search(cit) and tipo in ("casa", "impianto"):
            esito(False, "è una misura: la danno i sensori"); continue
        if _RE_TEMPO.search(fatto):
            esito(False, "vale solo per quel giorno"); continue
        if _parole(fatto) <= _CHI_E | _parole(nome):
            esito(False, "chi scrive lo dice già il profilo"); continue
        if not giorno and p.get("durata") == "giorni" or not giorno and (_RE_SCADE.search(cit) or _RE_SCADE.search(fatto)):
            esito(False, "scade da solo in pochi giorni"); continue
        if _RE_SENSORE.search(fatto):
            esito(False, "i nomi dei sensori li dà la configurazione, non un ricordo"); continue
        if _RE_INCERTO.search(fatto):
            esito(False, "non ne sei sicuro nemmeno tu"); continue
        parentela = (tipo in ("casa", "identita", "relazione") or re.search(r"\bsi chiama(?:no)?\b", _piano(fatto))) and _RE_PARENTELA.search(fatto) and _RE_PARENTELA.search(cit)
        # «cena con Flora» e' un impegno di chi scrive; «Flora ha il dentista» no
        if tipo not in ("identita", "relazione", "ricorrenza") and not parentela and (sogg == "altra_persona" or not giorno and any(
                re.search(rf"\b{re.escape(_piano(n))}\b", _piano(fatto)) for n in famiglia)):
            esito(False, "riguarda un'altra persona: va chiesto a lei"); continue
        if tipo == "ricorrenza":
            fatto = re.sub(r"\b(\d{1,2})/(\d{1,2})(?:/20\d\d)?\b", lambda m: "%d %s" % (
                int(m[1]), _MESI[int(m[2]) - 1]) if 1 <= int(m[2]) <= 12 else m[0], fatto)
            fatto = re.sub(r"\s+(?:del\s+)?20\d\d\b", "", fatto)
        ora = _ora(str(p.get("ora") or ""), _frase_di(cit, t.raw_text)) if giorno else ""
        del_giorno = {str(giorno.day), str(giorno.year), _MESI[giorno.month - 1], *ora.split(":"), str(int(ora[:2] or 0)), *_FESTE.get((giorno.month, giorno.day), "").split()} if giorno else set()
        nuove = _aggiunte(fatto, detto_tutto, {nome, *famiglia, *del_giorno, *_date_ricavabili(t.raw_text, t.observed_at)})
        if nuove:
            esito(False, "aggiunge cose non dette: " + ", ".join(nuove)); continue
        esito(True, "da confermare")
        if giorno:
            esiti[-1] = Esito(**{**esiti[-1].__dict__, "giorno": giorno.isoformat(), "ora": ora})
    return unisci(esiti)


_VUOTE = frozenset("il lo la i gli le un una di a da in con su per e che del della dei delle nel nella al alla si ha è sono".split())


def _parole(t: str) -> set[str]:
    return {p for p in re.findall(r"\w+", _piano(t)) if p not in _VUOTE and (len(p) > 2 or p.isdigit())}


def simili(a: str, b: str) -> bool:
    x, y = _parole(a), _parole(b)
    return bool(x and y) and len(x & y) / len(x | y) >= 0.7


_CHI_E = frozenset("utente persona scrive chiama nome chi parla".split())       # «L'utente e' Silvio»
_LIMITI = frozenset("non poco poca pochi poche mai senza quasi solo soltanto nessun nessuna piu meno troppo".split())


def contenuto(nuovo: str, noto: str) -> bool:
    """Il fatto noto dice gia' tutto quello che dice il nuovo. «Sono affidabili» non e' contenuto in
    «sono poco affidabili»: le parole che limitano o negano devono esserci in tutti e due."""
    n, v = _parole(nuovo), _parole(noto)
    return len(n) >= 2 and n <= v and (v & _LIMITI) <= n


def corretto_da(e: Esito, prima: list[Esito]) -> Esito | None:
    """Il fatto accettato in precedenza che questo corregge, se la persona ha detto di essersi sbagliata."""
    c = _parole(e.corregge)
    for v in reversed(prima):
        b = _parole(v.fatto)
        if v.accettato and len(c) >= 2 and len(c & b) / min(len(c), len(b) or 1) >= 0.6:
            return v
    return None


def unisci(esiti: list[Esito]) -> list[Esito]:
    """Lo stesso fatto detto due volte resta uno solo, con piu' prove; una correzione dice cosa sostituisce."""
    out: list[Esito] = []
    for e in esiti:
        vecchio = corretto_da(e, out) if e.accettato and e.corregge else None
        if vecchio is not None:
            out.append(Esito(**{**e.__dict__, "sostituisce": vecchio}))
        elif e.accettato:
            for k, v in enumerate(out):
                if v.accettato and v.giorno == e.giorno and simili(e.fatto, v.fatto):
                    if (v.turno.ref != e.turno.ref):
                        out[k] = Esito(**{**v.__dict__, "altre_prove": v.altre_prove + ((e.turno, e.citazione),)})
                    break
            else:
                out.append(e)
        else:
            out.append(e)
    return out
