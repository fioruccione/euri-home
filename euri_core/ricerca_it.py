"""Dalla frase dell'utente alle parole da cercare nel verbatim (italiano, senza embedding).

L'indice FTS5 trova solo parole identiche: chi oggi scrive «cinema» non trova il «film» di ieri, e
un «si» o un «di» in comune basta a pescare un turno che non c'entra. Qui si tolgono le parole
vuote e si aggiungono singolare/plurale e parole dello stesso argomento. Tutto deterministico.

Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import re
import unicodedata

_VUOTE = frozenset("""
a ad ai al alla alle allo agli all anche ancora altro altra altri altre adesso allora anzi avere abbiamo ho hai ha
hanno avevo avevi aveva avevamo avevano avete avuto basta bella bello bene beh be c che chi ci ciao come cosa cose
con col coi cui cio ciò cosi così d da dal dai dalla dalle dallo dagli davvero de dei del della delle dello degli
dentro di dire dici dico dice detto dopo dove due e è ed ecco era ero eri erano eravamo essere euri fa fai faccio
fare fatto forse fra gia già gli grazie i il in infatti io l la le lei lo loro lui ma mah me meno mi mia mie miei
mio molto ne né nei nel nella nelle nello negli niente no noi non nostra nostro nulla o ogni ok okay oppure ora
per perche perché pero però piu più poco poi posso possiamo potresti prima proprio ps puoi può qua qual quale quali
quando quanto quanta quanti quante quasi quel quella quelle quelli quello questa queste questi questo qui
quindi s sa sai se sei sempre senza si sì siamo siete solo sono sopra sotto sta stai stanno stare stato stata sto
su sua sue sui sul sulla sulle suo suoi t te ti tra troppo tu tua tue tuo tuoi tutta tutte tutti tutto un una uno
va vai vado vabbe vabbè ve vedere verso vero vi voglio volevo volevamo vuoi x
ricordo ricordi ricorda ricordami ricordare ricordate memoria parlava parlavo parlavi parlavamo parlato parlare
dicevo dicevi dicevamo diceva accennato raccontato scritto
oggi ieri domani dopodomani stasera stamattina stanotte mattina pomeriggio sera notte giorno giorni
""".split())

# Parole che in casa si usano per la stessa cosa. Poche e sicure: un gruppo largo porta rumore.
_ARGOMENTI = tuple(frozenset(g.split()) for g in (
    "cinema film pellicola proiezione",
    "medico dottore dottoressa visita ospedale ambulatorio",
    "dentista denti dente",
    "vacanza vacanze viaggio viaggi ferie gita",
    "ristorante pizzeria trattoria",
    "macchina auto automobile",
    "meccanico officina tagliando",
    "scuola compito compiti interrogazione professore professoressa",
    "lavoro ufficio",
    "pannelli pannello fotovoltaico fotovoltaici solare solari",
    "corrente elettricità consumo consumi bolletta bollette",
    "riscaldamento termosifone termosifoni radiatore radiatori caldaia termostato",
    "letto dormire dormito dormo sonno",
    "compleanno onomastico anniversario",
    "correre corro corre corsa corse jogging",
    "marito moglie coniuge",
))

def aggiungi_sinonimi(gruppi) -> None:
    """Parole equivalenti di una casa precisa, per esempio "moglie flora". Le passa l'applicazione."""
    global _ARGOMENTI
    _ARGOMENTI += tuple(g for g in (frozenset(x.lower().split()) for x in gruppi) if g not in _ARGOMENTI)


_RE_CHIEDE = re.compile(
    r"\bricordi\b|\b(si parlava|parlavamo|(abbiamo|avevamo) parlato|dicev(i|amo))\b|"
    r"\b(ti|te lo|te l'|te la|mi|me lo|me l'|me la) ?(ho|avevo|avevi|hai) (\w+ )?"
    r"(detto|dett[ae]|scritto|spiegato|raccontato|accennato|consigliato|proposto|suggerito)\b", re.I)
_RE_DI_EURI = re.compile(
    r"\b(mi|me lo|me l'|me la) ?(hai|avevi) (\w+ )?(detto|dett[ae]|risposto|spiegato|consigliato|proposto|suggerito)\b|"
    r"\b(dicevi|rispondevi|la tua risposta)\b", re.I)


def _piano(p: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", p.lower()) if not unicodedata.combining(c))


_VUOTE_PIANE = frozenset(_piano(p) for p in _VUOTE)


def _dritto(testo: str) -> str:
    return (testo or "").replace("’", "'")


def chiede_un_ricordo(testo: str) -> bool:
    """«Ricordi?», «ti avevo detto…», «si parlava di…»: la risposta sta in conversazioni passate."""
    return bool(_RE_CHIEDE.search(_dritto(testo)))


_RE_INTERROGATIVA = re.compile(
    r"^(?:(?:e|ma|ok|ciao|euri|allora|scusa|senti)\b[\s,.;]*)*(?:quando|quant[oaie]|dov['e]|come|com'|cosa|cos'|che (?:ora|ore|giorno|temperatura|"
    r"consumi|produzione|marca|cosa|ne)|chi|perche|perché|qual[ei]?|conosci|sai|hai|puoi|riesci|ricordi)", re.I)


def solo_domanda(testo: str) -> bool:
    """«Quando e' il mio onomastico?» non dice nulla; «domani vado al cinema, che dici?» si'."""
    t = _dritto(testo).strip()
    return "?" in t[-3:] and len(t) < 90 and bool(_RE_INTERROGATIVA.match(t))


def chiede_parole_di_euri(testo: str) -> bool:
    """«Cosa mi avevi consigliato?»: qui le vecchie risposte di Euri servono davvero."""
    return bool(_RE_DI_EURI.search(_dritto(testo)))


def parole_da_cercare(testo: str) -> list[str]:
    """Parole significative, poi le loro varianti. Vuota se la frase non contiene un argomento."""
    base: list[str] = []
    for p in re.findall(r"\w+", _dritto(testo)):
        p = _piano(p)
        if len(p) > 1 and p not in _VUOTE_PIANE and p not in base:
            base.append(p)
    altre: list[str] = []
    for p in base:
        for g in _ARGOMENTI:
            piane = {_piano(x) for x in g}
            if p in piane:
                altre += sorted(piane)
        if len(p) >= 5 and p[-1] in "aeio":          # camera/camere, film resta film
            altre += [p[:-1] + v for v in "aeio"]
    return base + [p for p in dict.fromkeys(altre) if p not in base]
