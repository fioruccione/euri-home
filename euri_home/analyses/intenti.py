"""Intenti e campi: capire se un messaggio chiede i fatti di casa, senza riconoscere frasi intere.

1. ``leggi`` traduce le parole in **concetti** con un vocabolario (dati, non espressioni regolari);
2. ``scegli`` applica una tabella di regole sui concetti e dice quale ha deciso: finisce nel registro.
Per una parola nuova basta aggiungerla al vocabolario. Una parola sconosciuta non è un errore: vuol dire che la
frase può parlare d'altro, quindi senza un riferimento alla casa si lascia la conversazione al modello.

3. Se le regole non bastano, ``dubbia`` dice se chiedere un sì o no sul significato al modello (``mem_service``).

Le date le leggono ``consumi`` e ``diario``. Solo libreria standard. Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

#: concetto -> parole o locuzioni; ``*`` in fondo a una parola = qualsiasi finale
VOCABOLARIO = {
    # chi scrive racconta lui, non chiede
    "NARRA": "ti racconto|ti dico|ti devo dire|ti devo raccontare|ti volevo dire|volevo dirti|volevo raccontarti|indovina|"
             "ti ho detto|ti ho raccontato|ti spiego|sapessi",
    "CHIEDE": "cosa|cos|che|quale|quali|qual|quando|quanto|quanta|quanti|quante|come|com|perché|dove|hai notato|hai visto|"
              "hai registrato|c è|ci sono|c era|c erano",
    "RACCONTA": "raccont*|dimmi|dirmi|dici|fammi|riassum*|riepilog*|elenc*|legg*|mostra*|parlami|aggiornami|spiegami|sintesi|"
                "resoconto|riassunto|panoramica|punto della situazione",
    "ACCADERE": "success*|succed*|capitat*|accadut*|avvenut*|novità|mi sono pers*|ci siamo pers*|mi sono perdut*",
    "DIARIO": "diario|fatti notevoli|fatti particolari|fatti importanti|memorie storiche|memoria storica|memorie di casa|memoria di casa",
    "ATTENZIONE": "attenzione|preoccup*|da segnalare|da sapere|dovrei sapere|devo sapere|da tenere d occhio|da controllare|fuori posto|"
                  "fuori dal normale|fuori dal solito|fuori norma|merita*|degn*|rilevant*",
    "PROBLEMA": "problem*|anomali*|guast*|malfunzionament*|imprevist*|inconvenient*",
    "ANDARE": "com è andat*|come è andat*|com è stat*|come è stat*|com è passat*|come è passat*|come sono andat*",
    "NOTEVOLE": "particolar*|notevol*|stran*|insolit*|interessant*|important*|curios*|special*|anomal*|di bello|di brutto|di nuovo|salient*",
    # casa di qualcun altro, o altri argomenti: anche se la frase nomina la casa
    "CASA": "casa|abitazione|appartamento|tra queste mura|tra le mura",
    "FUORI": "film|serie|libro|romanzo|partita|puntata|episodio|telegiornale|notizi*|giornal*|mondo|italia|politic*|guerra|storia|"
             "lavoro|ufficio|scuola|gioco|videogioco|sogno|calcio|campionato|governo|città|paese|vicin*|collega|colleghi|"
             "casa sua|casa loro|casa di mi*|casa dei|casa del*|casa bianca|casa editrice|grande fratello",
    # tre richieste diverse: che cosa c'è, che cosa vorrebbe dire, che cosa è successo
    "SENSORE": "sensore|sensori|dispositiv*|apparecch*|entità",
    "RAGIONA": "collegament*|collegar*|collegher*|dedurre|deduc*|deduzion*|dedurr*|interpret*|spiegazion*|spiegare|spiegaz*|penserest*|"
               "capirest*|ipotes*|ipotizz*|perché|come mai|come funziona*|cos è il|cos è la|cos è l|cos è lo|cos è un|cos è una|a cosa serve|a che serve|significa|vuol dire|"
               "in base a cosa|che relazione|che rapporto|dipende",
    "TECNICO": "temperatur*|riscald*|termosif*|termostat*|valvol*|caldaia|gas|consum*|elettric*|corrente|energia|kwh|bollett*|"
               "fotovoltaic*|pannell*|climatizzator*|condizionator*|gradi",
}
#: parole che da sole non cambiano argomento (articoli, preposizioni, tempo, cortesia, richiami a Euri)
NEUTRE = """a ad ai al alla alle allo agli all e ed o oppure ma però poi in nel nella nelle nei negli nello nell di da dal dalla dalle dallo
dai dagli dall del della delle dello dei degli dell su sul sulla sulle per tra fra con il lo la le i gli l un uno una un' mi ti ci si vi ne me te tu io
noi voi lui lei è e' era erano sono sia stato stata stati state c hai ha ho abbiamo avete hanno avuto non più molto tanto troppo poco qualcosa
qualche qualcuno qualcun niente nulla tutto tutta tutti tutte altro altra altre altri cose fatto fatti evento eventi momento momenti
secondo parere opinione mio mia miei mie tuo tua tuoi nostro nostra nostri nostre questo questa questi queste quest quel quella quello quelli
scorso scorsa scorsi scorse passato passata passati ultimo ultima ultimi ultime ultimamente recente recentemente periodo giorno giorni giornata
giornate settimana settimane mese mesi anno anni oggi ieri altroieri avantieri finora sempre mai durante fino corso inizio fine metà prima dopo
quindi allora insomma dunque invece mentre anche ancora solo proprio davvero almeno così bene bello bella brutto
euri ciao ehi hey buongiorno buonasera senti scusa scusami grazie favore prego cortesia piacere sì si no ok
puoi potresti sai sapresti vorrei voglio volevo riesci devo dovrei posso potrei dire farmi fare dare dammi sapere vedere vedi guarda
fai adesso ora via stati stat qui qua lì ciò natale vigilia santo stefano capodanno primo feste vacanze ferie weekend fine mancavo assente""".split()
_CIFRE = re.compile(r"\d+(?:[:.,]\d+)?$")


def parole(testo: str) -> list[str]:
    """Minuscole, apostrofi e accenti battuti male sistemati: "cos'e' successo" -> cos è successo."""
    low = (testo or "").lower().replace("’", "'").replace("‘", "'").replace("`", "'")
    low = re.sub(r"\be'(?!\w)", "è", low)
    low = re.sub(r"\b(perch|poich)(?:e'|è|e)(?!\w)", r"\1é", low)
    low = re.sub(r"\b(novit|citt|met)a'?(?!\w)", r"\1à", low)
    return re.findall(r"[a-zàèéìòóùú]+|\d+(?:[:.,]\d+)?", low)


def _compila(voci):
    return sorted((tuple(v.split()) for v in voci.split("|")), key=len, reverse=True)


_VOCI = {c: _compila(v) for c, v in VOCABOLARIO.items()}


def _uguale(parola: str, modello: str) -> bool:
    return parola.startswith(modello[:-1]) if modello.endswith("*") else parola == modello


@dataclass(frozen=True)
class Lettura:
    concetti: frozenset
    ignote: tuple                 # parole fuori vocabolario: la frase può parlare d'altro
    domanda: bool                 # c'è un punto interrogativo, un interrogativo in apertura o un "raccontami"


def leggi(testo: str, note=()) -> Lettura:
    """``note``: parole che chi chiama sa già leggere (mesi, giorni, numeri)."""
    pp = parole(testo)
    trovati, coperte = set(), set()
    for c, voci in _VOCI.items():
        for v in voci:
            for i in range(len(pp) - len(v) + 1):
                if all(_uguale(p, m) for p, m in zip(pp[i:], v)):
                    trovati.add(c); coperte.update(range(i, i + len(v)))
    noto = set(NEUTRE) | set(note)
    ignote = tuple(p for i, p in enumerate(pp) if i not in coperte and p not in noto and not _CIFRE.match(p))
    # l'interrogativo conta se apre una frase ("cosa è successo"), non in mezzo ("è successo che...")
    apre = False
    for frase in re.split(r"[.!?;:,\n]+|\b(?:e|ma|euri|ciao|senti|scusa)\b(?!')", (testo or "").lower().replace("’", "'")):
        q = parole(frase)[:2]
        apre = apre or any(_uguale(q[0], v[0]) and len(v) == 1 or tuple(q) == v for v in _VOCI["CHIEDE"]) if q else apre
    return Lettura(frozenset(trovati), ignote, "?" in (testo or "") or apre or "RACCONTA" in trovati)


#: (nome, concetti necessari, condizioni). La prima che vale decide; ``casa`` = serve la casa oppure nessuna parola ignota,
#: ``periodo`` = serve un periodo, ``sicura`` = nessuna parola ignota in ogni caso.
REGOLE = (
    ("diario", {"DIARIO"}, ()),
    ("accaduto", {"ACCADERE"}, ("casa",)),
    ("attenzione", {"ATTENZIONE"}, ("casa", "riferimento")),
    ("problemi", {"PROBLEMA"}, ("casa", "riferimento")),
    ("andamento", {"ANDARE", "CASA"}, ("periodo",)),
    ("notevole", {"NOTEVOLE"}, ("casa", "riferimento", "periodo")),
    ("racconto", {"RACCONTA"}, ("sicura", "periodo")),
)


#: verbi e attributi che stanno in una domanda di inventario ("quali sensori puoi leggere?")
_INVENTARIO = set("""leggere legge leggi vedere vede controllare controlli conosci conoscere disponibili disponibile disponi disposizione
collegati collegate cui elenco lista accesso usare usi home assistant ricevi monitorare monitori percepire percepisci""".split())
_CONGIUNTIVO = re.compile(r"(?:[aei]ss(?:e|i|ero|imo)|foss(?:e|i|ero|imo)|dess(?:e|ero)|stess(?:e|ero))$")


_APERTURA = re.compile(r"^(?:(?:e|ma|euri|quindi|allora|ciao|scusa|senti)\b[ ,]*)*")
_CORTESIA = re.compile(r"se (?:puoi|riesci|vuoi|ti va|possibile|è possibile|non ti|hai tempo|hai voglia|sai|ti ricordi|ricordi)\b")
_AUSILIARE = {"è", "ha", "hai", "hanno", "sono", "era", "erano", "abbiamo", "avete", "stato", "stata"}


def condizione(testo: str) -> bool:
    """"quando interviene X, quanto resta fermo Y?", "se Y riparte, significa che...?": si chiede come vanno le cose di regola,
    non quando sono successe. "Quando ha suonato il campanello?" invece chiede una data."""
    low = _APERTURA.sub("", " ".join((testo or "").lower().replace("’", "'").split()))
    prima, virgola, dopo = low.partition(",")
    if not virgola or not dopo.strip() or "?" not in dopo or _CORTESIA.match(low):
        return False
    if re.match(r"se |nel caso ", prima):
        return True
    return bool(re.match(r"(?:quando|ogni volta che|appena|dopo che) ", prima)) and not set(parole(prima)) & _AUSILIARE


def ipotetica(testo: str) -> bool:
    """"se il finestrone fosse aperto...": un caso immaginato o generale, non una domanda sui dati registrati."""
    if condizione(testo):
        return True
    pp = parole(testo)
    return any(p == "se" and any(_CONGIUNTIVO.search(q) and q not in ("stesse", "stessi", "stesso", "messe", "messi") for q in pp[i + 1:i + 9])
               for i, p in enumerate(pp))


_SPIEGAMI = re.compile(r"\b(?:come (?:funzion|è fatt|e' fatt|è collegat)\w*|a (?:che|cosa) (?:cosa )?serv\w+|che cos(?:'è|a è)|cos'è)\b")


_CONCLUDE = re.compile(r"(?:(?:e|ma|euri|ah|ok)\b[ ,]*)*(?:quindi|allora|dunque|visto che|dato che|siccome)\b|.*\bquindi\b")


def conclude(testo: str) -> bool:
    """"quindi è scattato il salvavita?": una conclusione da confermare o correggere. "quindi quanto abbiamo speso?" chiede un numero."""
    low = (testo or "").lower()
    return "?" in low and bool(_CONCLUDE.match(low)) and not re.search(r"\bquand[oi]\b|\bquant[oaie]\b", low)


#: "a che temperatura parte?", "a quanti watt scatta?": al presente si chiede la soglia, non un fatto registrato
_SOGLIA = re.compile(r"\ba (?:che|quale|quali|quant[ie]) (?!ora\b|ore\b)\w+ (?:\w+ )?(?:parte|partono|scatta|interviene|riparte|si (?:accend|spegn|ferm|attiv)\w+)\b")


def di_regola(testo: str) -> bool:
    """Si chiede com'è fatta o come si comporta una cosa, non che cosa è successo: "come funziona il riscaldamento?".
    "cos'è successo" è un'altra domanda."""
    low = " ".join((testo or "").lower().replace("’", "'").split())
    return ipotetica(testo) or conclude(testo) or bool(_SOGLIA.search(low)) or bool(_SPIEGAMI.search(low)) and not leggi(testo).concetti & {"ACCADERE", "NARRA", "NOTEVOLE"}


def tipo(testo: str, periodo: bool = False, note=()) -> str | None:
    """"inventario" | "ragionamento" | None. Lo storico lo riconoscono le analisi, che ne leggono anche il periodo:
    "perché ieri abbiamo consumato tanto?" resta loro."""
    l = leggi(testo, note)
    if "NARRA" in l.concetti:
        return None
    if ipotetica(testo) or conclude(testo) or "RAGIONA" in l.concetti and l.domanda:
        return None if periodo else "ragionamento"
    guarda = "CASA" in l.concetti and set(parole(testo)) & {"vedi", "vedere", "leggere", "leggi", "controllare", "controlli"}
    if ("SENSORE" in l.concetti or guarda) and l.domanda and all(p in _INVENTARIO for p in l.ignote):
        return "inventario"
    return None


_DIRE = (r"(?:dett\w*|dir(?:mi|ti|telo|melo|tela|mela|ci)|spiega(?:t\w*|r\w+)|racconta(?:t\w*|r\w+)|accennat\w*|parla(?:t\w*|r\w+)|insegnat\w*|"
         r"scritt\w*|riferit\w*|confidat\w*|suggerit\w*|informat\w*|avvisat\w*)")
_FRA_NOI = re.compile(
    r"\b(?:(?:te|me|ce) ?l[oaie']? ?|ti |mi |t'|m'|ne )(?:ho|hai|ha|hanno|abbiamo|avete|avevo|avevi|aveva|avevano|avevamo) (?:\w+ ){0,2}?" + _DIRE + r"\b|"
    r"\b(?:abbiamo|avevamo) (?:\w+ ){0,2}?parlato\b|\b(?:parlavamo|si parlava|dicevamo|ti dicevo|mi dicevi|dicevi)\b|"
    r"\b(?:è|e'|era|sono|sei) stat[oaie] .{1,40}?\b(?:a|ad) " + _DIRE + r"\b|\b(?:ricordi|ti ricordi|rammenti)\b")
_FONTE = re.compile(
    r"\bcome (?:fai a|lo|l'hai|hai fatto a|mai) ?(?:sai|saper\w*|saput\w*|conoscer\w*|scopert\w*|scoprir\w*)\b|"
    r"\b(?:da chi|da dove|dove|come|chi) .{0,25}\b(?:saput\w*|imparat\w*|sentit\w*|appres\w*|scopert\w*|insegnat\w*|preso (?:quest|l'inform)\w*)\b|"
    r"\bchi (?:te|ti|t')\b.{0,20}" + _DIRE + r"\b|\bqual è la (?:tua )?fonte\b")
_CHE_COSA_DETTO = re.compile(r"\b(?:cosa|cos'|che|chi|quando|quante volte|dove|in che occasione)\b[^,;?]{0,40}?(?:" + _FRA_NOI.pattern + ")")


def memoria(testo: str) -> str | None:
    """Conversazioni passate e conoscenza tecnica sono due cose diverse.
    "pura": si chiede che cosa, chi o quando è stato detto, oppure da dove viene una conoscenza; "mista": la domanda è un'altra,
    ma dà per scontato che se ne sia parlato ("come ti ho spiegato, X fa Y, no?"); None: non c'entra."""
    low = " ".join((testo or "").lower().replace("’", "'").split())
    if "?" not in low and not leggi(testo).domanda:
        return None                                   # chi racconta "mi hanno detto che..." non sta chiedendo
    if _FONTE.search(low) or _CHE_COSA_DETTO.search(low):
        return "pura"
    return "mista" if _FRA_NOI.search(low) else None


_PREMESSA = re.compile(r"^[^?.!]{0,40}?(?:" + _FRA_NOI.pattern + r")[^?.!,]{0,25}?(?:\bche\b|,)\s*")


def senza_premessa(testo: str) -> str:
    """"ieri mi hai detto che X, giusto?" -> "X, giusto?": quel "ieri" dice quando se n'è parlato, non quando è successo qualcosa."""
    low = " ".join((testo or "").lower().replace("’", "'").split())
    return _PREMESSA.sub("", low, count=1) or testo if memoria(testo) == "mista" else testo


def dubbia(l: Lettura, periodo: bool) -> bool:
    """Una domanda che nomina la casa, un periodo o un accaduto e che nessuna regola ha riconosciuto: vale una seconda opinione."""
    return l.domanda and not l.concetti & {"NARRA", "FUORI"} and (bool(l.concetti & {"CASA", "ACCADERE"}) or periodo)


def scegli(l: Lettura, periodo: bool, anche_tecnico=False) -> str | None:
    """Nome della regola che riconosce una richiesta sui fatti di casa, oppure None."""
    c = l.concetti
    if not l.domanda or "NARRA" in c or "FUORI" in c:
        return None
    if "TECNICO" in c and not anche_tecnico:       # prima provano le analisi di temperature e consumi
        return None
    for nome, servono, condizioni in REGOLE:
        if not servono <= c:
            continue
        if "casa" in condizioni and not ("CASA" in c or not l.ignote):
            continue
        if "riferimento" in condizioni and not ("CASA" in c or periodo):   # "devo preoccuparmi?" da solo può essere altro
            continue
        if "periodo" in condizioni and not periodo or "sicura" in condizioni and l.ignote:
            continue
        return nome
    return None
