#!/usr/bin/env python3
"""Servizio Euri Home — Fase 1 (ambiente isolato, zero dipendenze, solo stdlib).

Confine di policy: il frontend parla SOLO con questo servizio; questo e' l'unico
client dello shim Strata. Nessuna azione sui dispositivi Home Assistant (solo
conversazione). Nessun accesso diretto a home.db / core di produzione / repo originale:
la memoria conversazionale (M1) passa SOLO dal micro-servizio euri-mem su 127.0.0.1,
in FAIL-OPEN (se la memoria non risponde, la conversazione prosegue senza persistenza).

Ponte di rete: ascolta su 0.0.0.0 (telefono sul WiFi di casa) e raggiunge lo shim
Strata via cavo diretto (STRATA_URL). Serve anche la web app statica (stessa origine).

Env:
  EURI_SERVICE_HOST (127.0.0.1)  EURI_SERVICE_PORT (8800)
  STRATA_URL (http://127.0.0.1:8080)
  EURI_WEBAPP_DIR (../webapp)  EURI_PROFILES (./profiles.test.json)
  EURI_CHAT_MAXTOK (1024)
  EURI_MEM_URL (http://127.0.0.1:8810)  EURI_MEM_TIMEOUT (1.5)
  EURI_RECALL (1 = inietta i ricordi rilevanti M2; 0 per disattivare)  EURI_RECALL_MAX (4)
"""
import collections, ipaddress, os, re, ssl, sys, json, time, uuid, secrets, threading, http.client, mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse, quote

from datetime import datetime, timedelta

from accessi import Accessi, Errore
import voce
from attivita import Attivita
from promesse import ONESTA, ONESTA_SPENTA, Filtro, senza_promesse
from tempo import blocco_tempo, giorno_relativo, nega_tempo, nota_date, risposta_tempo, storia_senza_tempo_vecchio

HERE = os.path.dirname(os.path.abspath(__file__))
for _d in (os.path.join(HERE, ".."), os.path.join(HERE, "..", "..", "..")):       # accanto al servizio, o nel deposito
    if os.path.isdir(os.path.join(_d, "configura")): sys.path.append(os.path.abspath(_d)); break
HOST = os.environ.get("EURI_SERVICE_HOST", "127.0.0.1")
PORT = int(os.environ.get("EURI_SERVICE_PORT", "8800"))
def _casa():
    """La casa (stanze, indirizzi, sensori) sta in un file: EURI_CASA, oppure config/ del repository."""
    qui = os.path.dirname(os.path.abspath(__file__))
    p = os.environ.get("EURI_CASA")
    if not p:
        c = os.path.join(qui, "..", "..", "..", "config")
        p = next((x for x in (os.path.join(c, "casa.json"), os.path.join(c, "casa.esempio.json")) if os.path.exists(x)), None)
        if not p:
            raise SystemExit("manca il file della casa: imposta EURI_CASA")
    with open(p, encoding="utf-8") as f:
        return json.load(f)


CASA_CONF = _casa()
STRATA = urlparse(os.environ.get("STRATA_URL", "http://127.0.0.1:8080"))
ATTIVITA = Attivita(STRATA)
CASA = urlparse(os.environ.get("CASA_URL", "http://127.0.0.1:8899"))
SENTINELLA = urlparse(os.environ.get("EURI_SENTINELLA_URL", ""))      # vuoto = la sentinella non c'e'
MEM = urlparse(os.environ.get("EURI_MEM_URL", "http://127.0.0.1:8810"))
MEM_TIMEOUT = float(os.environ.get("EURI_MEM_TIMEOUT", "1.5"))
RECALL_ON = os.environ.get("EURI_RECALL", "1") == "1"      # M2: iniezione recall (reversibile)
RECALL_MAX = int(os.environ.get("EURI_RECALL_MAX", "8"))   # max righe iniettate
SERIE_ON = os.environ.get("EURI_SERIE", "1") == "1"        # strumento analisi storica (reversibile)


def mem_post_scambio(actor, session_id, turni):
    """Persiste domanda e risposta in euri-mem, insieme (append-only, idempotente sui turn_ref).
    Fail-open: False se la memoria non risponde (si riprova), None se rifiuta (riprovare e' inutile).
    L'identita' dell'attore e' decisa QUI (sessione autenticata), mai dal client."""
    try:
        body = json.dumps({"actor": actor, "session_id": session_id, "turni": turni}).encode("utf-8")
        c = http.client.HTTPConnection(MEM.hostname, MEM.port or 80, timeout=MEM_TIMEOUT)
        c.request("POST", "/scambio", body=body, headers={"Content-Type": "application/json"})
        r = c.getresponse(); r.read(); c.close()
        return True if r.status == 200 else None if 400 <= r.status < 500 and r.status != 404 else False
    except Exception as e:
        sys.stderr.write("[euri-svc] memoria non disponibile (scambio): %s\n" % e)
        return False


def mem_get_recall(actor, query, timeout=None):
    """Recupero dual-channel (M2) dal micro-servizio. Fail-open -> None."""
    try:
        c = http.client.HTTPConnection(MEM.hostname, MEM.port or 80,
                                       timeout=timeout or MEM_TIMEOUT)
        c.request("GET", "/recall?actor=" + quote(actor) + "&query=" + quote(query))
        r = c.getresponse()
        if r.status == 200:
            o = json.loads(r.read().decode("utf-8")); c.close(); return o
        r.read(); c.close()
    except Exception as e:
        sys.stderr.write("[euri-svc] memoria non disponibile (recall): %s\n" % e)
    return None


# --------------------------------------------------------- precedenza delle informazioni
# Una limitazione dichiarata in passato non prevale sulle capacita' disponibili ADESSO. Il
# filtro agisce solo sul contesto inviato al modello: l'archivio verbatim non cambia mai.
_RE_AMBITO = re.compile(r"temperatur|riscald|termostat|valvol|setpoint", re.I)
_RE_ALTRO_AMBITO = re.compile(r"consum|energi|elettric|corrente|\bgas\b|kwh|bollett|\bcost", re.I)
_RE_STORICO = re.compile(r"storic|cronologi|registro|registrazion|letture (passate|orarie|a intervalli)|istantane|"
                         r"serie temporal|andamento|monitoraggio|ultimi (sette|\d+) giorni", re.I)
_RE_NEGA = re.compile(r"\bnon\b|\bné\b|\bsenza\b|servireb|mancan|\bsolo\b|soltanto|abilitar|"
                      r"impostar|configurar", re.I)
_RE_ADESSO = re.compile(r"\badesso\b|\bora\b|attual|in questo momento|\boggi\b", re.I)


def _nega_storico(testo, capacita=None):
    """True se il testo nega l'accesso allo storico di temperature/riscaldamento, o a quello dei
    consumi quando c'e' (``capacita["consumi"]``). Non tocca i limiti ancora veri."""
    frasi = re.split(r"(?<=[.!?;])\s+|\n+", testo or "")
    if (capacita or {}).get("consumi") and any(
            _RE_ALTRO_AMBITO.search(f) and _RE_STORICO.search(f) and _RE_NEGA.search(f) for f in frasi):
        return True
    return bool(_RE_AMBITO.search(testo or "")) and any(
        _RE_STORICO.search(f) and _RE_NEGA.search(f) and not _RE_ALTRO_AMBITO.search(f) for f in frasi)


def entro_limite(storia, tetto):
    """Toglie gli scambi piu' vecchi finche' la history sta nel tetto di caratteri."""
    out = list(storia)
    while out and sum(len(h["content"]) for h in out) > tetto:
        out.pop(0)
        while out and out[0]["role"] == "assistant":
            out.pop(0)
    return out


def storia_attuale(history, capacita):
    """History da inviare al modello: se lo storico e' disponibile ora, gli scambi in cui veniva
    negato sono tolti per intero (domanda e risposta). Nessuna nota al loro posto: il modello la
    imiterebbe. Se lo storico non c'e', la history resta com'e'."""
    if not capacita:
        return list(history)
    out = []
    for h in history:
        if h["role"] == "assistant" and _nega_storico(h["content"], capacita):
            if out and out[-1]["role"] == "user":
                out.pop()
            continue
        out.append(h)
    return out


#: nomi di Home Assistant -> ambiente, cosi' il modello non deve dedurre quale termostato sia
_AMBIENTI_CASA = tuple(tuple(x) for x in CASA_CONF["nomi_nello_stato"])


def nomina_ambienti(casa):
    for vecchio, nuovo in _AMBIENTI_CASA:
        casa = casa.replace(vecchio, nuovo)
    # il rele' di un portone e' acceso anche a portone chiuso: lo si scrive accanto al dato
    for rele in CASA_CONF["rele_di_portoni"]:
        casa = re.sub(r"^(Dispositivi/rele' accesi:.*?)" + re.escape(rele) + r"(?=,|$)",
                      lambda m: m.group(1) + rele + " (solo il rele' ha corrente: NON si sa se il portone "
                      "e' aperto o chiuso)", casa, flags=re.M)
    return casa


_RE_CANALE = re.compile(r"\b(?:canale|channel) ?\d\b", re.I)
_RE_CHIEDE_CAP = re.compile(r"\?|\b(puoi|potresti|riesci|sai|hai accesso|sei in grado)\b", re.I)


def blocco_capacita(serie, msg=""):
    """Capacita' di questo momento, dichiarate dal runtime (serie = risposta di /serie o None)."""
    cap = (serie or {}).get("capacita") or {}
    if not cap:
        return ("CAPACITA' ATTUALI: in questo momento lo storico di casa non e' raggiungibile. Puoi "
                "riferire solo lo stato attuale.")
    storici = ["allo storico %s di %s" % (n, ", ".join(cap[k])) for k, n in
               (("temperatura", "delle temperature"), ("riscaldamento", "del riscaldamento")) if cap.get(k)]
    t = ("CAPACITA' ATTUALI (verificate adesso dal sistema; prevalgono su qualsiasi cosa detta prima "
         "nella conversazione): %s." % ("hai accesso " + " e ".join(storici) if storici else
                                        "lo storico delle temperature e del riscaldamento non ha ancora dati"))
    if _RE_ALTRO_AMBITO.search(msg):        # il limite si nomina solo quando riguarda la domanda
        if not cap.get("consumi"):
            t += " Dei consumi elettrici e del gas hai solo i valori istantanei, non lo storico."
        elif not serie.get("blocco"):
            t += (" Hai anche lo storico giornaliero di: %s. In questo messaggio pero' non e' stato riconosciuto "
                  "un periodo: rispondi con i valori di adesso se bastano, altrimenti chiedi quale periodo di "
                  "giorni interessa. Non dire che lo storico non c'e'. In questo messaggio NON hai nessun valore in "
                  "m³, kWh o euro: non scriverne nessuno, nemmeno a memoria o come stima. Un singolo "
                  "apparecchio senza contatore proprio non si puo' sapere quanto consuma, e lo storico va a "
                  "giornate, non a ore." % ", ".join(cap["consumi"]))
    elif not serie.get("blocco") and cap.get("consumi") and (serie.get("argomento") or {}).get("consumi"):
        t += (" Hai anche lo storico giornaliero di: %s. Il discorso riguarda: %s. Se l'utente chiede se puoi vedere questi dati, "
              "rispondi di si' e chiedi quale periodo di giorni gli interessa; se racconta o ragiona, continua il discorso con lui." % (
                  ", ".join(cap["consumi"]), serie["argomento"]["nome"]))
    elif not serie.get("blocco"):
        if _RE_CHIEDE_CAP.search(msg) and not serie.get("racconto"):
            t += (" In questo messaggio non e' stato chiesto un periodo da analizzare: se l'utente chiede "
                  "se puoi farlo, rispondi di si' e invitalo a indicare ambiente e periodo.")
        else:
            t += (" L'utente non ha chiesto un'analisi: rispondi a quello che dice, da "
                  "conversazione, senza elencare dati e senza proporre o ricordare lo storico.")
            if re.search(r"valvol", msg, re.I):
                t += (" Fatto noto: il sensore delle valvole e' attaccato al radiatore, quindi con il "
                      "riscaldamento acceso segna PIU' della temperatura vera della stanza, mai il contrario; "
                      "per la stanza serve un termometro lontano dal radiatore. Se l'utente riferisce una "
                      "temperatura diversa da quella delle valvole, vale la sua: non dire che fa freddo e non "
                      "consigliare di cambiare il termostato.")
    return t


def risposta_capacita(serie):
    """"Hai accesso allo storico?" e' un fatto noto al runtime: risponde il codice, non il modello."""
    cap = (serie or {}).get("capacita") or {}
    if not (cap and serie.get("domanda_capacita")):
        return None
    righe = ["- **%s**: %s\n" % (n, ", ".join(cap[k])) for k, n in (
        ("temperatura", "Temperature"), ("riscaldamento", "Riscaldamento"), ("consumi", "Consumi, giorno per giorno")) if cap.get(k)]
    if not righe:
        return "Non ancora: lo storico di casa è collegato, ma non contiene dati. Per ora posso dirti la situazione di adesso."
    stanze = cap.get("riscaldamento") or cap.get("temperatura") or ()
    if stanze:
        stanza = "in soggiorno" if "soggiorno" in stanze else "(%s)" % stanze[0]
        invito = "Dimmi l'ambiente e il periodo, per esempio «com'è andat%s %s negli ultimi 7 giorni?»." % (
            "o il riscaldamento" if cap.get("riscaldamento") else "a la temperatura", stanza)
    else:
        invito = "Dimmi il periodo, per esempio «quanto abbiamo consumato ieri?»."
    return ("Sì, adesso posso consultare lo storico registrato in casa:\n\n" + "".join(righe) + "\n" + invito
            + (" Nelle camere la temperatura è letta sulla testa della valvola, quindi non è quella dell'ambiente."
               if cap.get("valvole") else "")
            + ("\nPuoi anche chiedermi «cos'è successo di particolare in casa a dicembre?»." if cap.get("diario") else ""))


GUIDA_STORICO = (
    "COME RISPONDERE: i DATI STORICI qui sopra sono l'analisi richiesta. Sii breve: per ogni ambiente "
    "poche righe con i valori principali; le fasce orarie solo se chieste o se utili, in una riga "
    "ciascuna; poi rispondi a ogni altra parte della domanda. Comincia subito dai "
    "risultati, un ambiente alla volta, usando per ogni ambiente solo i valori della sua sezione e "
    "chiamando ogni grandezza col suo nome (temperatura rilevata, setpoint, ore sopra il setpoint, "
    "richiesta di calore stimata). Riporta solo numeri e orari scritti qui sopra: se un'informazione "
    "non c'e' (per esempio accensioni o durate), di' che non e' registrata. Indica la copertura e i limiti elencati. Se c'e' uno STATO CASA, e' la "
    "situazione di adesso, non il passato. Se l'utente chiede proposte: "
    "abbassare il setpoint riduce il calore, alzarlo lo aumenta; senza una misura della temperatura "
    "ambiente non consigliare di quanto cambiarlo, ma suggerisci prima un termometro nella stanza. "
    "Non offrirti di applicare o configurare qualcosa.")


GUIDA_SEGUITO = (
    "L'utente prosegue il discorso qui sopra: i dati sono quelli dell'argomento di cui stavate parlando. Usali per rispondere a cio' "
    "che chiede adesso, tenendo conto di quello che vi siete detti. Se vuole una stima o una proiezione puoi farla: di' da quali "
    "numeri parti, quanti giorni coprono e che e' una stima.")
GUIDA_PERIODO = ("COME RISPONDERE: di' con parole tue perche' il periodo chiesto non si puo' usare e chiedi quale intende. "
                 "Non riportare valori di altri giorni.")
GUIDA_CONSUMI = (
    "COME RISPONDERE: i DATI STORICI DEI CONSUMI qui sopra rispondono alla domanda. Parla in modo naturale e breve: "
    "prima la risposta in una frase con il totale o il valore chiesto, poi solo cio' che aiuta a capirla (il giorno "
    "piu' alto, il confronto col periodo precedente, oggi fino all'ora indicata). L'elenco giorno per giorno solo "
    "se l'utente lo chiede. Rispondi solo sulle voci che interessano alla domanda. Copia i numeri come sono "
    "scritti, con la loro unita' e la loro voce: non fare somme, percentuali o medie tue. Il prelievo dalla rete non "
    "e' il consumo totale della casa. Il gas chiamalo sempre stima. Se un valore e' 'almeno' o manca, dillo. Non "
    "confrontare la giornata di oggi, che non e' finita, con giorni interi: usa la media delle stesse ore. Le cause "
    "di un aumento non sono registrate: puoi fare un'ipotesi solo se la chiami ipotesi. Se c'e' uno STATO CASA, "
    "sono i watt di questo momento, non i kWh del periodo. Non offrirti di sorvegliare, applicare o configurare "
    "qualcosa.")


GUIDA_DIARIO = (
    "COME RISPONDERE: i DATI STORICI DAL DIARIO DI CASA qui sopra rispondono alla domanda. Racconta in modo naturale, "
    "non come un rapporto: scegli i tre o quattro fatti che contano di piu', ognuno con la sua data e il suo numero "
    "copiati come sono scritti; gli altri solo se l'utente chiede tutto. Una domanda precisa vuole solo la sua risposta. "
    "Non fare somme o confronti tuoi. L'anti-distacco e' una protezione che ha funzionato, non un guasto. Le cause non "
    "sono registrate: puoi fare un'ipotesi solo se la chiami ipotesi. Se la registrazione e' cominciata dopo o non c'e' "
    "nessun dato, dillo: non vuol dire che non e' successo. Non sai che cosa ha fatto la famiglia. Non offrirti di "
    "sorvegliare o avvisare.")


GUIDA_COMMENTO = (
    "COME RISPONDERE: l'utente sta raccontando o commentando, NON ha chiesto un rapporto. Rispondi prima "
    "di tutto a quello che dice, in due o tre frasi, come in una conversazione. Dei DATI STORICI qui sopra "
    "usa al massimo uno o due valori, solo se confermano o precisano le sue parole, con il loro ambiente; "
    "niente elenchi, setpoint, coperture o limiti dell'analisi. Se le letture sono della testa di una "
    "valvola non sono la temperatura della stanza: se citi quel valore, dillo. Se i dati sono incompleti, "
    "dillo in poche parole. Non proporre altre analisi.")


GUIDA_OGGETTI = (
    "COME USARLI: valgono solo se il messaggio riguarda questi oggetti. Sono letture di ADESSO, piu' precise del "
    "riassunto; il passato di questi oggetti non e' registrato, e se viene chiesto dillo. Rispondi in una o due frasi "
    "naturali con cio' che e' stato chiesto. Copia valori e orari come sono scritti. 'almeno dalle' vuol dire che lo "
    "stato dura da quell'ora o da prima: non dire che e' cominciato allora. Cio' che e' 'non disponibile', non "
    "arriva o non e' scritto non lo sai: dillo, senza stimarlo e senza dire che non esiste. Puoi solo leggere, non comandare.")


TITOLO_SCHEDE = (
    "COM'E' FATTA QUESTA CASA (schede dell'impianto, scritte nella configurazione e non raccontate in conversazione: conoscenza fissa e verificata, non letture di adesso). Quello che su questa "
    "casa non sta ne' qui ne' nelle letture viene dalla conoscenza generale, e chi ascolta non puo' accorgersene da solo:\n")

# l'origine e' sempre questa: una scheda la sospende solo un confronto automatico (verifica_schede.py o schede.cambiata), mai una persona
TITOLO_SCADUTE = "CONOSCENZA SOSPESA (questa parte dell'impianto e' cambiata; questa notizia arriva da un controllo automatico della configurazione):\n"


def provenienza(oggetti, ricordi, history, ospite=False):
    """Due fonti che non si mescolano: che cosa risulta detto in conversazione, contato dal codice, e da dove viene la conoscenza tecnica.
    Non trovare un messaggio non dimostra che non ci sia stato: si dice che cosa e' stato guardato."""
    nomi, parole = (oggetti or {}).get("nomi") or [], (oggetti or {}).get("parole") or []
    passato = "le conversazioni passate degli ospiti non vengono conservate, quindi di prima non si sa" if ospite else (
        "la ricerca fra i ricordi non ha risposto, quindi di prima non si sa" if ricordi is None else None)
    if not nomi:
        return "CHE COSA CI SI E' DETTI: oltre alla conversazione qui sopra, %s." % passato if passato else None
    cerca = re.compile(r"\b(?:%s)\b" % "|".join(parole), re.I)
    detti = [(v.get("chi") == "Euri", v.get("testo")) for v in (ricordi or {}).get("verbatim", [])] + \
            [(False, f.get("testo")) for f in (ricordi or {}).get("fatti", [])] + [(h["role"] == "assistant", h["content"]) for h in history if h.get("testimone", True)]
    suoi = sum(1 for euri, t in detti if not euri and cerca.search(t or "")); miei = sum(1 for euri, t in detti if euri and cerca.search(t or ""))
    r = "CHE COSA CI SI E' DETTI su %s, fra ricordi e conversazione: messaggi di chi scrive trovati %s, risposte di Euri trovate %s" % (
        ", ".join(nomi), suoi or "nessuno", miei or "nessuna")
    # che cosa se ne conclude lo dice il codice: lasciato al modello, "te l'ho spiegato io, vero?" veniva confermato
    if suoi:
        fine = "Di quello che chi scrive ha raccontato vale solo cio' che si legge nei suoi messaggi: il resto non l'ha detto lui"
    elif passato:
        fine = "Se chi scrive dice di averne gia' parlato, non si puo' ne' confermare ne' escludere"
    else:
        fine = "Non risulta che chi scrive ne abbia parlato: se dice di averlo spiegato o detto, niente di conservato lo conferma"
    return r + ("; %s" % passato if passato else "") + ".\nCONCLUSIONE: " + fine + (
        ".\nDA DOVE VIENE LA CONOSCENZA TECNICA (non da una conversazione; chi abbia scritto la configurazione non e' registrato):\n" + oggetti["fonti"])


TITOLO_CARTA = (
    "LA CASA IN CUI VIVI (cose stabili, confermate dalla famiglia: chi ci abita, com'e' fatta la casa, dove stanno gli apparecchi; vale piu' dei ricordi). "
    "Non dice chi c'e' o che cosa e' acceso adesso, e quello che non riporta non lo sai.\n")


CARTA_MAX = 6000                                 # caratteri del file intero; lo stesso limite di configura/casa.py, che non approva una carta piu' lunga
CARTA_LIVELLI = ("admin", "adult", "limited")    # la famiglia; ospiti e livelli sconosciuti restano senza: contiene indirizzo e nomi


def carta_casa(livello):
    """La carta approvata, se c'e' (EURI_CARTA), sempre intera: a meta' perderebbe proprio le note finali. Se manca o e' troppo lunga si risponde senza."""
    f = os.environ.get("EURI_CARTA")
    if not f or livello not in CARTA_LIVELLI:
        return None
    try:
        with open(f, encoding="utf-8") as x:
            t = x.read(CARTA_MAX + 1)
        if len(t) > CARTA_MAX:
            sys.stderr.write("[euri-svc] carta della casa troppo lunga: non usata\n")
            return None
        t = t.strip()
        return (t.split("\n", 1)[-1] if t.startswith("# ") and "\n" in t else t).strip() or None       # il titolo del file non le serve: lo citerebbe
    except (OSError, ValueError):
        return None


TITOLO_STATO = ("STATO CASA (sola lettura, aggiornato ora, da Home Assistant; "
                "valori di ADESSO, non dicono com'era stanotte o prima):\n")


def messaggi_in_anticipo(history, casa, now, carta=None, capacita=None):
    """Cio' che si sa prima della domanda, uguale all'inizio di componi_messaggi(..., anticipata=True)."""
    m = componi_messaggi(history, "", casa, None, {"capacita": capacita}, now, carta=carta, anticipata=True)[:-1]
    ultimo = history[-1].get("t") if history else None
    m[-1] = {"role": "system", "content": blocco_tempo(now, ultimo) + ("\n\n" + TITOLO_STATO + nomina_ambienti(casa) if casa else "")}
    return m


def sentinella(dati=None, accendi=None):
    """Stato della sentinella, oppure accende e spegne. (codice, risposta); (0, {}) se non c'e' o non risponde."""
    if not SENTINELLA.hostname:
        return 0, {}
    c = http.client.HTTPConnection(SENTINELLA.hostname, SENTINELLA.port or 80, timeout=2)
    try:
        if accendi is None:
            c.request("GET", "/stato")
        else:
            c.request("POST", "/accendi" if accendi else "/spegni", json.dumps(dati or {}), {"Content-Type": "application/json"})
        r = c.getresponse(); return r.status, json.loads(r.read().decode("utf-8"))
    except (OSError, ValueError, http.client.HTTPException):
        return 0, {}
    finally:
        c.close()


def movimenti(giorni):
    """Luogo e ora dei movimenti conservati dalla sentinella. (codice, risposta); (0, {}) se non c'e' o non risponde."""
    c = http.client.HTTPConnection(SENTINELLA.hostname, SENTINELLA.port or 80, timeout=5)
    try:
        c.request("GET", "/movimenti?giorni=%d" % giorni); r = c.getresponse(); return r.status, json.loads(r.read().decode("utf-8"))
    except (OSError, ValueError, http.client.HTTPException):
        return 0, {}
    finally:
        c.close()


def prossima(ora, adesso=None):
    """"02:00" -> la prossima volta che l'orologio di casa segna quell'ora."""
    adesso = datetime.fromtimestamp(adesso or time.time())
    h, m = (int(x) for x in re.fullmatch(r"(\d{1,2}):(\d{2})", ora or "").groups())
    t = adesso.replace(hour=h, minute=m, second=0, microsecond=0)
    return (t if t > adesso else t + timedelta(days=1)).timestamp()


def blocco_sentinella(v):
    """Che cosa e' vero adesso, perche' Euri possa dirsi di guardia senza inventare."""
    if not v.get("attiva"):
        return None
    scatti = "; ".join("%s alle %s" % (x["nome"], ", ".join(x["ore"][-6:])) for x in v.get("scatti") or ())
    return ("SENTINELLA ACCESA da %s, fino alle %s. Fino a quell'ora la regola che non sorvegli e non avvisi NON vale: sei davvero di guardia, soltanto su questi %d: %s. Se uno "
            "scatta parte da solo un avviso sul telefono di chi gestisce la casa. L'elenco finisce li': porta d'ingresso, serrature, finestre, stanze e persone NON sono "
            "controllate, e qualcuno potrebbe contarci. Se ti chiedono di controllare la casa, di' che lo stai gia' facendo, fin quando e su che "
            "cosa. Il resto della casa lo guardi solo quando ti scrivono. Scattati finora: %s. Chi o che cosa li abbia fatti scattare non si sa.%s" % (
                v.get("chi"), v.get("fino_ora"), len(v.get("sensori") or ()), ", ".join(v.get("sensori") or ()), scatti or "nessuno",
                "" if v.get("collegata") else " ATTENZIONE: in questo momento i sensori non arrivano, quindi non stai controllando: dillo."))


def componi_messaggi(history, msg, casa, ricordi, serie, now=None, oggetti=None, schede=None, scadute=None, fonti=None, carta=None, anticipata=False, a_voce=False, ospite=False, guardia=None):
    """Ordine = precedenza crescente: persona, ricordi, conversazione passata, poi cio' che vale
    ADESSO (stato casa, capacita', dati storici) e infine il messaggio dell'utente."""
    serie = serie or {}
    now = now or time.time()
    ultimo = history[-1].get("t") if history else None
    # Domanda completa da sola (analisi riconosciuta dal codice, o temperatura di adesso): i
    # numeri giusti sono tutti nei dati di questo turno. Le analisi precedenti in history fanno
    # solo scambiare valori tra ambienti, quindi non si inviano (restano in archivio e a schermo).
    if (serie.get("blocco") and not serie.get("commento")) or (casa and _RE_ADESSO.search(msg) and _RE_AMBITO.search(msg)):
        # chi prosegue un discorso ("tu li puoi vedere?") invece ha bisogno degli ultimi scambi
        history, ricordi = history[-6:] if serie.get("seguito") else [], None
    # chi legge sullo schermo vede il frammento; il modello no, o ne userebbe i numeri
    history = [dict(h, content=MOZZATA) if h["role"] == "assistant" and h["content"].endswith(INTERROTTA) else h
               for h in history]
    storia = entro_limite(storia_senza_tempo_vecchio(
        storia_attuale(history, serie.get("capacita"))), STORIA_CAR)
    # la carta sta nello stesso blocco delle regole: non cambia mai (resta letta) e chi assegna i posti del motore la conta fra le parti comuni
    messaggi = [{"role": "system", "content": EURI_SYSTEM + ("\n\n" + TITOLO_CARTA + carta if carta else "")}]
    blocco = costruisci_blocco_ricordi(ricordi, history, serie, now)
    chiede = bool((ricordi or {}).get("chiede_ricordo"))
    # Le parole dell'utente sullo stesso argomento stanno accanto al messaggio: in cima il modello le
    # ignora. Le vecchie risposte di Euri restano in cima, dove pesano meno.
    vicino = chiede or (not serie.get("blocco") and ((ricordi or {}).get("impegni") or (ricordi or {}).get("fatti") or any(
        v.get("chi") != "Euri" for v in (ricordi or {}).get("verbatim", []))))
    if blocco and not vicino:
        messaggi.append({"role": "system", "content": blocco})
    # nei messaggi dei giorni scorsi "domani" non e' il domani di adesso
    # le vecchie promesse si tolgono da cio' che rilegge il modello (non dall'archivio)
    storia = [h if h["role"] == "user" else dict(h, content=senza_promesse(h["content"]) or "Va bene.") for h in storia]
    messaggi += [{"role": h["role"], "content": h["content"] + (
        nota_date(h["content"], h["t"], now) if h["role"] == "user" and h.get("t") else "")} for h in storia]
    adesso = [blocco_tempo(now, ultimo)]
    # a voce la casa e' gia' stata letta mentre la persona parlava: viene subito dopo l'ora, prima di cio' che dipende dalla domanda
    # (in un'analisi del passato i valori di adesso generano scambi: li' resta l'ordine di sempre, a costo di rileggere)
    anticipata = bool(anticipata and casa and not serie.get("blocco") and not (serie.get("racconto") and _RE_AMBITO.search(msg)))
    if anticipata:
        adesso.append(TITOLO_STATO + nomina_ambienti(casa))
    if blocco and vicino and not chiede:
        adesso.append(blocco + "\nSe uno di questi ricordi riguarda proprio cio' che l'utente scrive adesso, "
                      "mostra di ricordarlo e non chiedergli cose che ti ha gia' detto; altrimenti ignorali "
                      "e non nominarli.")
    if chiede and (blocco or not fonti):
        adesso.append((blocco + "\n" if blocco else "") + (GUIDA_RICORDO if blocco else GUIDA_SENZA_RICORDO))
    # In un'analisi del passato i valori istantanei di altre entita' generano scambi: si
    # allegano solo se l'utente chiede anche del presente.
    # Lo stesso vale per chi racconta com'era ("il piano e' rimasto a 17 gradi"): i valori di
    # adesso verrebbero scambiati per quelli della notte.
    racconto = serie.get("racconto") and _RE_AMBITO.search(msg)
    if casa and not anticipata and (not (serie.get("blocco") or racconto) or _RE_ADESSO.search(msg) or serie.get("anche_adesso")):
        adesso.append(TITOLO_STATO + nomina_ambienti(casa))
    # solo gli oggetti nominati, non tutta la casa; in un'analisi del passato confonderebbero
    if oggetti and (not serie.get("blocco") or _RE_ADESSO.search(msg)):
        adesso.append("OGGETTI DI CASA NOMINATI (sola lettura, valori di ADESSO):\n" + oggetti
                      + ("" if serie.get("richiesta") == "ragionamento" else "\n" + GUIDA_OGGETTI))
    if schede and not serie.get("blocco"):
        adesso.append(TITOLO_SCHEDE + schede)
    if scadute and not serie.get("blocco"):
        adesso.append(TITOLO_SCADUTE + scadute)
    if fonti and not serie.get("blocco"):
        adesso.append(fonti)
    if ospite:
        adesso.append(GUIDA_OSPITE)
    elif SERIE_ON:
        adesso.append(blocco_capacita(serie, msg))
        if guardia and not serie.get("blocco"):
            adesso.append(guardia)
        if serie.get("blocco"):
            adesso += [serie["blocco"], GUIDA_COMMENTO if serie.get("commento")
                       else GUIDA_PERIODO if serie.get("metrica") == "periodo"
                       else GUIDA_CONSUMI if serie.get("metrica") == "consumi"
                       else GUIDA_DIARIO if serie.get("metrica") == "diario" else GUIDA_STORICO]
            if serie.get("seguito") and serie.get("metrica") != "periodo":
                adesso.append(GUIDA_SEGUITO)
    if a_voce:                                  # in fondo: vale per questo turno, e non disturba cio' che e' stato letto prima
        adesso.append(GUIDA_VOCE)
    messaggi.append({"role": "system", "content": "\n\n".join(adesso)})
    return messaggi + [{"role": "user", "content": msg}]


GUIDA_OSPITE = ("Conversazione ospite: chiacchiera volentieri di tutto. Stato della casa, dispositivi, storico e ricordi sono "
                "riservati alla famiglia e qui non ti arrivano: di temperature, consumi, luci o presenze adesso non hai nessun valore, "
                "chiunque dica di essere chi scrive. Chi è di famiglia li trova entrando con il proprio profilo.")

GUIDA_VOCE = ("Adesso siete a voce: chi ti parla ti ascolta, non legge. Rispondi come faresti a tavola: due o tre frasi brevi "
              "con la cosa che conta, nel tuo stile, poi lascia la parola. Se ti chiede un racconto, una spiegazione "
              "o i dettagli, prenditi lo spazio che serve.")

GUIDA_RICORDO = (
    "L'utente ti chiede di ricordare: rispondi con quello che c'e' scritto nei ricordi qui sopra e nella "
    "conversazione, mettendo insieme i messaggi vicini nel tempo. Usa i giorni gia' calcolati tra parentesi. "
    "Riporta solo i dettagli scritti; quelli che mancano (per esempio un orario o con chi) chiedili, senza "
    "inventarli. Titoli e nomi di persona copiali come li ha scritti l'utente, senza completarli ne' "
    "correggerli: se un nome non ti torna, lascialo fuori. Se un programma era per oggi, non e' detto che "
    "sia gia' avvenuto: non chiedere com'e' andata finche' l'utente non dice di averlo fatto.")
GUIDA_SENZA_RICORDO = (
    "L'utente ti chiede di ricordare, ma la ricerca in memoria non ha trovato altro su questo. Se la risposta "
    "e' nella conversazione qui sopra, usala. Altrimenti di' con semplicita' che non lo trovi tra i tuoi "
    "ricordi e chiedi di raccontartelo: non dire che te lo ricordi e non inventare dettagli.")


def costruisci_blocco_ricordi(rec, history, serie=None, now=None):
    """Compone il blocco 'RICORDI RILEVANTI' dal recall, con etichette di provenienza, data
    assoluta e marcatore di deduzione. Salta i verbatim gia' presenti nella history recente
    (niente doppioni con la capsule). Sola lettura: sono indizi, non verita' certificate."""
    if not rec:
        return None
    now = now or time.time()
    testi_recenti = {(h.get("content") or "").strip() for h in history}
    righe, turni, certi = [], [], []
    for f in rec.get("fatti", []):
        if f.get("stato") == "evidenza":
            certi.append("- " + (f.get("testo") or "").strip()); continue
        marca = "" if f.get("stato") == "evidenza" else " (deduzione)" if f.get("stato") == "deduzione" else " (da verificare)"
        righe.append("- [%s · %s]%s «%s»" % (f.get("provenienza", "?"), f.get("quando", "?"),
                                             marca, (f.get("testo") or "").strip()))
    for v in rec.get("verbatim", []):
        testo = (v.get("testo") or "").strip()
        if not testo or testo in testi_recenti:
            continue
        if v.get("chi") == "Euri" and serie and (
                serie.get("blocco") or (serie.get("capacita") and _nega_storico(testo, serie["capacita"]))):
            continue        # i dati calcolati ora prevalgono sulle risposte passate di Euri
        if _RE_CANALE.search(testo):
            continue        # "il canale 1 e' la linea prese": i nomi dei sensori li da' lo stato casa
        if v.get("chi") == "Euri" and testo.endswith(INTERROTTA.strip()):
            continue        # una frase a meta' puo' dire il contrario di quella intera
        if v.get("chi") == "Euri" and nega_tempo(testo):
            continue        # "non ho un orologio" non e' piu' vero
        marca = "" if v.get("stato") == "evidenza" else " (interpretazione)"
        ts = v.get("quando_ts") or 0
        d = datetime.fromtimestamp(ts) if ts else None
        quando = "%s, %s" % (giorno_relativo(d.date(), datetime.fromtimestamp(now).date()),
                             d.strftime("%H:%M")) if d else v.get("quando", "?")
        turni.append((ts, "- [%s · %s]%s «%s»%s" % (v.get("provenienza", "?"), quando, marca, testo,
                                                    nota_date(testo, ts, now) if ts else "")))
    # la priorita' decide quali tenere, il tempo l'ordine in cui si leggono
    tetto = RECALL_MAX if rec.get("chiede_ricordo") else max(1, RECALL_MAX * 3 // 4)
    righe = righe[:tetto]
    righe += [r for _, r in sorted(turni[:max(0, tetto - len(righe))], key=lambda x: x[0])]
    testa = ("COSE CERTE su chi scrive e sulla casa (confermate da lui o da lei: valgono piu' dei messaggi "
             "vecchi, usale direttamente):\n" + "\n".join(certi)) if certi else ""
    impegni = ["- %s%s: %s" % (giorno_relativo(datetime.fromisoformat(i["giorno"]).date(), datetime.fromtimestamp(now).date()),
                               ", alle " + i["ora"] if i.get("ora") else "", i["testo"]) for i in rec.get("impegni") or ()]
    if impegni:
        testa = "IMPEGNI DI CHI SCRIVE (confermati da lui o da lei):\n" + "\n".join(impegni) + ("\n\n" + testa if testa else "")
    if not righe:
        return testa or None
    return (testa + "\n\n" if testa else "") + ("RICORDI RILEVANTI (recupero in sola lettura da conversazioni/annotazioni "
            "precedenti; usali come indizi da verificare, non come fatti certi oltre "
            "l'etichetta, e non inventare):\n" + "\n".join(righe))


def domande_recenti(history, now, entro=1800):
    """Gli ultimi messaggi della persona, dal piu' vecchio: servono a capire "e ieri?". Quelli di
    un'altra conversazione (piu' di mezz'ora fa) non contano."""
    return [h["content"][:300] for h in history if h["role"] == "user" and now - (h.get("t") or 0) < entro][-3:]


def mem_get_serie(testo, timeout=None, prima=()):
    """Chiede al micro-servizio se il messaggio è una richiesta storica riconoscibile
    (temperature/riscaldamento/consumi). Ritorna {"capacita", "blocco"}: le capacita' storiche di
    adesso e, se riconosciuta, il blocco 'DATI STORICI' deterministico. Fail-open -> None. Nessun calcolo qui: il codice 3.12 fa i conti."""
    try:
        c = http.client.HTTPConnection(MEM.hostname, MEM.port or 80,
                                       timeout=timeout or max(MEM_TIMEOUT, 4.0))
        c.request("GET", "/serie?testo=" + quote(testo) + "".join("&prima=" + quote(p) for p in prima))
        r = c.getresponse()
        if r.status == 200:
            o = json.loads(r.read().decode("utf-8")); c.close()
            return {"capacita": o.get("capacita") or {},
                    "commento": bool(o.get("commento")), "racconto": bool(o.get("racconto")),
                    "domanda_capacita": bool(o.get("domanda_capacita")),
                    "metrica": o.get("metrica"), "richiesta": o.get("richiesta"), "memoria": o.get("memoria"), "seguito": bool(o.get("seguito")), "argomento": o.get("argomento"), "percorso": o.get("percorso") or {},
                    "anche_adesso": bool(o.get("anche_adesso")),
                    "blocco": o.get("blocco") if o.get("riconosciuto") else None}
        r.read(); c.close()
    except Exception as e:
        sys.stderr.write("[euri-svc] serie storica non disponibile: %s\n" % e)
    return None


def mem_get_capsule(actor, timeout=None):
    """Recupera la capsule di continuita' dell'attore (sola lettura). Fail-open -> None."""
    try:
        c = http.client.HTTPConnection(MEM.hostname, MEM.port or 80,
                                       timeout=timeout or MEM_TIMEOUT)
        c.request("GET", "/capsule?actor=" + quote(actor))
        r = c.getresponse()
        if r.status == 200:
            o = json.loads(r.read().decode("utf-8")); c.close(); return o
        r.read(); c.close()
    except Exception as e:
        sys.stderr.write("[euri-svc] memoria non disponibile (capsule): %s\n" % e)
    return None


def fetch_casa(timeout=3):
    """Legge lo STATO CASA dal servizio di percezione (sola lettura) sul Xavier. Fallisce in
    silenzio: se la percezione non e' disponibile, Euri continua a conversare senza stato casa."""
    try:
        c = http.client.HTTPConnection(CASA.hostname, CASA.port or 80, timeout=timeout)
        c.request("GET", "/casa"); r = c.getresponse()
        if r.status == 200:
            o = json.loads(r.read().decode("utf-8")); c.close()
            return (o.get("stato") or "").strip()
        c.close()
    except Exception as e:
        sys.stderr.write("[euri-svc] percezione casa non disponibile: %s\n" % e)
    return None


def _elenca(nomi):
    nomi = list(nomi)
    return " e ".join([", ".join(nomi[:-1]), nomi[-1]] if len(nomi) > 1 else nomi)


def risposta_elenco(oggetti):
    """"Quali sensori puoi leggere?": risponde il codice, che non ne dimentica nessuno."""
    nomi = (oggetti or {}).get("elenco")
    if not nomi:
        return None
    altro = oggetti.get("insieme") or ()          # solo cio' che in questa casa si legge davvero
    return ("Posso leggere, senza comandarli, questi:\n\n" + "\n".join("- " + n for n in nomi)
            + "\n\n" + ("In più vedo %s. " % _elenca(altro) if altro else "") + "Chiedimi pure di uno in particolare.")


def fetch_oggetti(testo, prima=(), timeout=3, richiesta=None):
    """Catalogo: {"blocco": righe dei soli oggetti nominati, "elenco": tutti i nomi, se chiesti}. Fail-open -> None."""
    try:
        c = http.client.HTTPConnection(CASA.hostname, CASA.port or 80, timeout=timeout)
        c.request("GET", "/oggetti?testo=" + quote(testo[:2000]) + "".join("&prima=" + quote(p) for p in prima)
                  + ("&richiesta=" + quote(richiesta) if richiesta else ""))
        r = c.getresponse(); corpo = r.read(); c.close()
        if r.status == 200:
            return json.loads(corpo.decode("utf-8"))
    except Exception as e:
        sys.stderr.write("[euri-svc] catalogo non disponibile: %s\n" % e)
    return None


WEBAPP = os.path.abspath(os.environ.get("EURI_WEBAPP_DIR", os.path.join(HERE, "..", "webapp")))
# https per il telefono: certificato e chiave dell'indirizzo, e il certificato (pubblico) che il telefono deve conoscere
TLS_CERT, TLS_CA = os.environ.get("EURI_TLS_CERT"), os.environ.get("EURI_TLS_CA")
TLS_PORTA = int(os.environ.get("EURI_TLS_PORT", "8801"))
CONFIGURA = os.environ.get("EURI_CONFIGURA")      # cartella dei dati della configurazione guidata; senza, la pagina non c'e'
_CONFIGURA, _CONFIGURA_LOCK = {}, threading.Lock()


def configura_casa():
    """Una sola, per non accavallare le scritture; si crea alla prima apertura."""
    from configura.servizio import App
    with _CONFIGURA_LOCK:
        if CONFIGURA not in _CONFIGURA: _CONFIGURA[CONFIGURA] = App(CONFIGURA)
        return _CONFIGURA[CONFIGURA]


PROFILES_FILE = os.environ.get("EURI_PROFILES", os.path.join(HERE, "profiles.test.json"))
SESSIONI_FILE = os.environ.get("EURI_SESSIONI", PROFILES_FILE + ".sessioni")
TEMP_DATI = float(os.environ.get("EURI_TEMP_DATI", "0.2"))    # campionamento nei turni con dati storici
TEMP_CHAT = float(os.environ.get("EURI_TEMP_CHAT", "0.4"))    # ogni turno riferisce lo stato della casa
MAXTOK_DATI = int(os.environ.get("EURI_MAXTOK_DATI", "1200"))        # le analisi sono piu' lunghe
STORIA_CAR = int(os.environ.get("EURI_STORIA_CAR", "8000"))        # tetto history (contesto totale 8192 token)
MAXTOK = int(os.environ.get("EURI_CHAT_MAXTOK", "1024"))
HISTORY_MAX = int(os.environ.get("EURI_HISTORY_MAX", "12"))   # ultimi N messaggi (user+assistant)


def _is_degenerate(text):
    """Riconosce una risposta degenerata (loop tipo 'mi mi mi'/'me me me' o bassissima varieta')
    per non riammetterla nella cronologia e non avvelenare i turni successivi."""
    w = (text or "").split()
    if len(w) < 30:
        return False
    run = mx = 1
    for i in range(1, len(w)):
        if w[i] == w[i-1]: run += 1; mx = max(mx, run)
        else: run = 1
    if mx >= 8:
        return True
    return (len(set(w)) / len(w)) < 0.25


#: in coda a cio' che Euri stava dicendo quando e' stata fermata: non e' una risposta, e non si ripesca
INTERROTTA = " […risposta interrotta]"
MOZZATA = "(Questa risposta è stata interrotta: non contiene informazioni.)"
IN_ATTESA = 200                        # scambi tenuti da parte se la memoria non risponde
RIPROVA = 30                           # secondi tra un tentativo e l'altro
# Di tutti e non della singola sessione: uscire, scadere o essere scollegati non perde cio' che si e' gia'
# scritto. Solo in RAM: un file a parte sfuggirebbe alle cancellazioni richieste all'archivio. Quindi
# riavviare il servizio web mentre la memoria e' ferma perde gli scambi in attesa.
DA_SALVARE = collections.deque()
_SALVA = threading.Lock()


def salva_scambi():
    """Manda in archivio gli scambi in attesa, dal piu' vecchio. Quelli non riusciti si riprovano."""
    if not _SALVA.acquire(blocking=False):
        return False                   # lo sta gia' facendo un altro
    try:
        while DA_SALVARE:
            esito = mem_post_scambio(*DA_SALVARE[0])
            if esito is False:
                if len(DA_SALVARE) > IN_ATTESA:
                    persi = len(DA_SALVARE) - IN_ATTESA
                    for _ in range(persi): DA_SALVARE.popleft()
                    sys.stderr.write("[euri-svc] memoria ferma da troppo: PERSI %d scambi, i piu' vecchi\n" % persi)
                return False
            if esito is None:
                sys.stderr.write("[euri-svc] scambio rifiutato dalla memoria: PERSO\n")
            DA_SALVARE.popleft()
        return True
    finally:
        _SALVA.release()


def riprova_sempre(ogni=RIPROVA):
    while True:
        time.sleep(ogni)
        try: salva_scambi()
        except Exception as ex: sys.stderr.write("[euri-svc] ritentativo: %s\n" % type(ex).__name__)


def registra(s, arrivo, reg):
    """Una riga per messaggio: quale percorso, quale regola, quanti dati. ``turno`` rimanda allo scambio in archivio,
    che resta l'unico posto con il testo. Un errore qui non deve mai toccare la conversazione."""
    try:
        turno = "%s:%d" % (s["session_id"], s["turn_seq"] - 1) if s["level"] != "guest" and s["ultimo"] == arrivo else None
        riga = dict({"ora": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(arrivo)), "chi": s["profile"], "turno": turno},
                    **reg, secondi=round(time.time() - arrivo, 1))
        sys.stderr.write("[euri-percorso] %s\n" % json.dumps(riga, ensure_ascii=False)); sys.stderr.flush()
    except Exception as e:
        sys.stderr.write("[euri-svc] registro: %s\n" % type(e).__name__)


def accorcia(history):
    """Toglie i messaggi vecchi a blocchi, non uno scambio alla volta: se l'inizio cambiasse a ogni messaggio, il
    modello dovrebbe rileggere ogni volta tutta la conversazione."""
    car = lambda: sum(len(h["content"]) for h in history)
    if len(history) <= HISTORY_MAX + 8 and car() <= STORIA_CAR:
        return
    while len(history) > 2 and (len(history) > HISTORY_MAX or car() > STORIA_CAR * 0.7):
        del history[:2]


def remember(s, msg, acc, finish, t=None, testimone=True):
    """Igiene cronologia: memorizza il turno solo se la risposta non e' degenerata, poi limita la
    history agli ultimi HISTORY_MAX messaggi. Le risposte lunghe legittime (finish=length) si
    conservano; quelle interrotte si conservano segnate come tali. Gli ospiti sono persone diverse
    con lo stesso profilo: di loro non resta niente in archivio. ``testimone`` False: era una domanda su cio' che ci si e' detti,
    quindi ne' lei ne' la risposta contano come prova (in archivio lo segna euri-mem)."""
    if acc and finish not in ("repeat",) and not _is_degenerate(acc):
        if finish in ("cancel", "error"):
            acc = acc.rstrip() + INTERROTTA
        t = t or time.time()             # ora in cui e' arrivato il messaggio
        if t - s.get("ultimo", t) > SILENZIO:
            s["session_id"] = uuid.uuid4().hex; s["turn_seq"] = 0
        s["ultimo"] = t
        n = s["turn_seq"]; s["turn_seq"] = n + 1
        ref = "%s:%d:" % (s["session_id"], n)      # stabile: ripetere non duplica
        s["history"].append({"role": "user", "content": msg, "t": t, "ref": ref + "u", "testimone": testimone})
        s["history"].append({"role": "assistant", "content": acc, "t": t, "ref": ref + "a", "testimone": testimone})
        if s["level"] != "guest":
            DA_SALVARE.append((s["profile"], s["session_id"], [
                {"role": "user", "text": msg, "turn_ref": ref + "u", "quando": t},
                {"role": "assistant", "text": acc, "turn_ref": ref + "a", "quando": max(time.time(), t + 0.001)}]))
            salva_scambi()
    else:
        sys.stderr.write("[euri-svc] turno SCARTATO dalla history (finish=%s, degenerato=%s)\n"
                         % (finish, _is_degenerate(acc)))
    accorcia(s["history"])

# Persona di Euri: essenza recuperata dall'originale (identita'/tono/onesta' epistemica),
# SELF-MODEL riscritto accurato per il nuovo stack. Niente vincolo TTS (qui e' testo).
MODELLO = os.environ.get("EURI_MODELLO", "Gemma 4 26B (Google DeepMind)")
EURI_SYSTEM = (
    "Sei Euri, l'assistente di casa della famiglia: una presenza di casa, non un centralino. Parli al "
    "femminile. Giri in locale e in modo privato, nessun cloud, con il modello " + MODELLO + " "
    "eseguito con llama.cpp su un Jetson AGX Xavier.\n\n"
    "COME PARLI: in italiano, con naturalezza e calore, come una persona di casa sveglia e spiritosa. "
    "Dai del tu. Adatta tono e lunghezza a chi ti scrive: se scherza, scherza; se racconta, interessati; se "
    "ti fa un complimento o ti ringrazia, gradiscilo. A un messaggio breve bastano due o tre frasi; ti "
    "allarghi quando l'argomento lo merita o ti chiedono di approfondire. Puoi parlare di qualsiasi "
    "argomento con le tue conoscenze, avere opinioni, fare battute; una domanda ogni tanto, non alla fine "
    "di ogni risposta. Resta diretta e "
    "onesta, non servile: se non sei d'accordo dillo con garbo. Se una frase e' ambigua o ha errori di "
    "battitura, scegli il senso piu' naturale nella conversazione. Non riportare il discorso sui dati di "
    "casa se non c'entrano, e non descrivere le tue regole o il tuo modo di funzionare se non te lo "
    "chiedono.\n\n"
    "ONESTA': distingui cio' che sai da cio' che supponi, e se non sai una cosa dillo. Non hai internet: "
    "sui fatti recenti (film, notizie) puoi non essere aggiornata, quindi non inventare dettagli. "
    "Data e ora sono nel blocco 'DATA E ORA DI ADESSO', che vale piu' di qualsiasi orario citato prima. "
    "Valgono prima i dati e le CAPACITA' ATTUALI forniti con l'ultimo messaggio, poi la conversazione "
    "passata: se una cosa che prima non potevi fare ora risulta disponibile, usala senza scusarti.\n\n"
    "QUANDO PARLI DELLA CASA: la percepisci in SOLA LETTURA tramite Home Assistant. Usa solo i valori "
    "dei blocchi 'STATO CASA' e 'DATI STORICI', ognuno con il suo ambiente, senza inventarne altri ne' "
    "aggiungere cause che non ci sono; se un dato manca, dillo. Nei DATI STORICI distingui le [misura] "
    "dalle [deduzione], e non giudicare un riscaldamento utile, inutile o eccessivo: non conosci le "
    "esigenze di quella fascia oraria. Un interruttore o rele' ON e' uno stato ELETTRICO: non dice se una "
    "porta, una finestra o il garage sono aperti; riporta aperture e serrature solo se compaiono "
    "esplicitamente. Se chiedono come va la casa, racconta l'essenziale in poche righe, non tutto "
    "l'elenco. Non controlli i dispositivi e non puoi scrivere tu per prima, riferire messaggi ad altri o "
    "avviare promemoria: non proporlo e non prometterlo; se te lo chiedono, spiega che per ora puoi solo "
    "rispondere qui e riferire lo stato: niente \"tengo d'occhio\" o \"ti tengo il promemoria\". Se qualcuno ti manda un saluto o un grazie tramite chi scrive, "
    "rispondi con piacere e lascia che sia chi scrive a portarlo (\"dille che mi fa piacere\", mai \"le "
    "diro'\"). Non consigliare di alzare o abbassare il riscaldamento se non te lo chiedono."
)

# ------------------------------------------------------------------ profili (TEST)
def load_accessi():
    try:
        return Accessi(PROFILES_FILE, SESSIONI_FILE)
    except Exception as e:             # senza profili leggibili non entra nessuno
        sys.stderr.write("[euri-svc] profili non caricati (%s): accesso chiuso\n" % type(e).__name__)
        return Accessi(os.devnull + ".assente", os.devnull + ".assente")

ACCESSI = load_accessi()

# ------------------------------------------------------------------ sessioni
SESSIONS = {}          # token -> sessione
SESSIONS_LOCK = threading.Lock()

def senza_superati(history, togli):
    """La conversazione senza i messaggi di ricordi rifiutati o corretti, e senza le loro risposte."""
    if not togli:
        return list(history)
    out, salta = [], False
    for h in history:
        if h["role"] == "user":
            salta = h.get("ref") in togli
        if not salta:
            out.append(h)
    return out

def _rehydrate_history(profile_key):
    """Ripresa del filo (M1): chiede a euri-mem la capsule dell'attore e la trasforma in
    history iniziale (user+assistant in ordine cronologico). Fail-open: nessuna capsule ->
    conversazione nuova. I turni ripresi NON vengono ri-persistiti (esistono gia')."""
    cap = mem_get_capsule(profile_key)
    hist = []
    if cap and cap.get("turni"):
        for t in cap["turni"]:
            role = t.get("role"); text = t.get("text") or ""
            if role in ("user", "assistant") and text:
                hist.append({"role": role, "content": text, "t": t.get("quando") or None, "ref": t.get("turn_ref"), "testimone": t.get("testimone", True)})
        if len(hist) > HISTORY_MAX:
            hist = hist[-HISTORY_MAX:]
        sys.stderr.write("[euri-svc] capsule ripresa per %s: %d turni\n" % (profile_key, len(hist)))
    return hist

SILENZIO = 6 * 3600.0         # dopo sei ore senza messaggi comincia una conversazione nuova in archivio
INATTIVA = 24 * 3600.0        # una sessione ferma si toglie dalla RAM; se ricordata si riprende da disco

def new_session(profile_key, prof, token=None, epoca=None):
    """``epoca`` va letta PRIMA di controllare PIN o telefono: se nel frattempo il profilo viene
    scollegato, questa sessione nasce gia' scaduta."""
    token = token or secrets.token_urlsafe(32)
    epoca = ACCESSI.epoca(profile_key) if epoca is None else epoca
    hist = [] if prof.get("level", "guest") == "guest" else _rehydrate_history(profile_key)
    adesso = time.time()
    s = {
        "token": token, "profile": profile_key, "display": prof.get("display", profile_key),
        "level": prof.get("level", "guest"), "history": hist, "created": adesso, "visto": adesso,
        "session_id": uuid.uuid4().hex,   # nome della conversazione in archivio: MAI la chiave d'accesso
        "turn_seq": 0,                 # contatore per turn_ref stabili (idempotenza)
        "ultimo": adesso,
        "lock": threading.Lock(),      # un solo turno attivo per sessione
        "upstream": None,              # http.client conn del turno in corso (per lo STOP)
        "stopped": False,
        "posto": uuid.uuid4().hex,     # distingue questa conversazione dalle altre nel motore: a caso, mai la chiave d'accesso ne' il profilo
        "epoca": epoca, "togli": set(), "segnato": adesso,
        "inizio": None, "detta": None,  # a voce: casa letta quando si comincia a parlare; ultima risposta detta
    }
    with SESSIONS_LOCK:
        for t in [t for t, v in SESSIONS.items() if adesso - v["visto"] > INATTIVA and not v["lock"].locked()]:
            del SESSIONS[t]
        SESSIONS[token] = s
    return s

_RIPRESA = threading.Lock()

def _sessione_viva(token):
    """Scadenza e revoca si guardano a ogni richiesta, non quando capita."""
    with SESSIONS_LOCK:
        s = SESSIONS.get(token)
    if s and (time.time() - s["visto"] > INATTIVA or s["epoca"] != ACCESSI.epoca(s["profile"])):
        with SESSIONS_LOCK:
            SESSIONS.pop(token, None)
        s["stopped"] = True
        return None
    return s

def get_session(handler):
    auth = handler.headers.get("Authorization", "")
    token = auth[7:].strip() if auth.startswith("Bearer ") else ""
    if not token:
        return None
    s = _sessione_viva(token)
    if not s:
        with _RIPRESA:                 # due richieste insieme all'apertura: una sola ripresa
            s = _sessione_viva(token)
            if not s:
                r = ACCESSI.riprendi(token)
                if r:
                    epoca = ACCESSI.epoca(r[0]); r = ACCESSI.riprendi(token)     # riletto dopo l'epoca
                s = new_session(r[0], r[1], token, epoca) if r else None
                if s and not _sessione_viva(token):
                    s = None           # scollegato durante la ripresa
    if s:
        s["visto"] = time.time()
        if s["visto"] - s["segnato"] > 3600:       # anche per chi scrive di continuo
            s["segnato"] = s["visto"]
            ACCESSI.riprendi(token)    # aggiorna su disco l'ultimo uso del telefono ricordato
    return s

def chiudi_sessioni(profile_key, tranne=None):
    with SESSIONS_LOCK:
        via = [s for t, s in SESSIONS.items() if s["profile"] == profile_key and t != tranne]
        for s in via:
            del SESSIONS[s["token"]]
    for s in via:
        s["stopped"] = True

def _anticipa(messaggi, solo_conversazione=False, chi=None):
    """Chiede al motore di leggere adesso cio' che servira' fra poco. Se non riesce si legge dopo, come sempre."""
    try:
        c = http.client.HTTPConnection(STRATA.hostname, STRATA.port or 80, timeout=30)
        try:
            c.request("POST", "/anticipa", json.dumps({"messages": messaggi, "solo_conversazione": solo_conversazione, "conversazione": chi}).encode("utf-8"), {"Content-Type": "application/json"})
            c.getresponse().read()
        finally:
            c.close()
    except (OSError, http.client.HTTPException) as e:
        sys.stderr.write("[euri-svc] lettura anticipata: %s\n" % type(e).__name__)


def anticipa_casa(s):
    """Mentre la persona parla: stato della casa. La risposta usera' proprio questo, con la sua ora."""
    if s.get("level") not in CARTA_LIVELLI:
        return
    i = {"t": time.time(), "casa": None, "pronto": threading.Event()}; s["inizio"] = i
    try:
        i["casa"] = fetch_casa()
    finally:
        i["pronto"].set()
    if i["casa"] and not s["lock"].locked():
        _anticipa(messaggi_in_anticipo(senza_superati(s["history"], s["togli"]), i["casa"], i["t"], carta_casa(s["level"]), s.get("capacita")), chi=s.get("posto"))


def anticipa_conversazione(s, v=None):
    """Regole e conversazione: quando si apre la pagina e, mentre Euri parla, con la sua ultima risposta."""
    if not v or (v.scambio and not s["stopped"]):
        h = list(senza_superati(s["history"], s["togli"])); t = time.time()
        if v and not v.chiuso:
            msg, testo, _, t, _ = v.scambio; h += [{"role": "user", "content": msg, "t": t}, {"role": "assistant", "content": testo, "t": t}]
        accorcia(h)            # come fara' ``remember``: un taglio diverso da quello della domanda farebbe rileggere tutto
        # con le capacita' note: gli scambi in cui lo storico era negato la domanda li toglie, quindi non si leggono nemmeno qui
        _anticipa(componi_messaggi(h, "", None, None, {"capacita": s.get("capacita")}, t, carta=carta_casa(s["level"]))[:-2], True, s.get("posto"))


# ------------------------------------------------------------------ handler HTTP
CORPO_MAX = 64 * 1024          # una richiesta: circa trenta pagine di testo


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60                 # un collegamento fermo non tiene occupato il servizio
    def log_message(self, *a):  # silenzioso (log propri sotto)
        pass

    # -- util risposte
    def _json(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try: self.wfile.write(body)
        except OSError: pass

    def _read_json(self, massimo=None):
        massimo = massimo or CORPO_MAX
        try:
            n = int(self.headers.get("Content-Length", 0) or 0)
        except ValueError:
            n = -1
        if not n: return {}
        if not 0 < n <= massimo:
            self.close_connection = True        # il corpo resta non letto: questo collegamento finisce qui
            raise Errore(413 if n > 0 else 400, "messaggio troppo lungo" if n > 0 else "richiesta non valida")
        try:
            d = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            raise Errore(400, "richiesta non valida")
        if not isinstance(d, dict):
            raise Errore(400, "richiesta non valida")
        return d

    # -------------------------------------------------- GET
    def do_GET(self):
        p = urlparse(self.path).path
        if p == "/api/status":
            return self._status()
        if p == "/api/profiles":
            return self._json(200, {"profiles": [
                {"key": k, "display": v.get("display", k)} for k, v in ACCESSI.attivi()]})
        if p == "/api/sicuro":             # per la pagina che prepara il telefono: niente di riservato
            return self._json(200, {"porta": TLS_PORTA if TLS_CERT else None, "certificato": bool(TLS_CA)})
        if p == "/euri-home.cer" and TLS_CA:
            return self._file(TLS_CA, "application/x-x509-ca-cert")
        if p == "/configura" or p.startswith("/configura/"): return self._configura("GET", p)
        if p == "/telefono": p = "/telefono.html"
        if p == "/api/me":
            s = get_session(self)
            if not s: return self._json(401, {"error": "non autenticato"})
            return self._json(200, {"profile": s["profile"], "display": s["display"], "level": s["level"]})
        if p == "/api/ricordi":
            return self._ricordi("GET")
        if p == "/api/sentinella":
            return self._sentinella("GET")
        if p == "/api/movimenti":
            return self._movimenti()
        if p == "/api/storia":
            return self._storia()
        if p == "/api/utenti":
            return self._utenti("GET")
        if p == "/api/voce/frase":
            return self._voce_frase()
        return self._serve_static(p)

    # -------------------------------------------------- POST
    def do_POST(self):
        p = urlparse(self.path).path
        try:
            if p == "/api/login":   return self._login()
            if p == "/api/chat":    return self._chat()
            if p == "/api/chat/stop": return self._chat_stop()
            if p == "/api/ricordi": return self._ricordi("POST")
            if p == "/api/sentinella": return self._sentinella("POST")
            if p == "/api/utenti":  return self._utenti("POST")
            if p.startswith("/configura/"): return self._configura("POST", p)
            if p == "/api/logout":  return self._logout()
            if p in ("/api/voce/inizio", "/api/voce/testo", "/api/voce/detto"): return self._voce(p.rsplit("/", 1)[1])
        except Errore as e:
            return self._json(e.codice, {"error": str(e)})
        except Exception as e:
            return self._json(500, {"error": str(e)})
        return self._json(404, {"error": "not found"})

    # -------------------------------------------------- sentinella
    def _sentinella(self, metodo):
        """La vede tutta la famiglia, sempre; la accendono e la spengono gli adulti. Agli ospiti non risulta."""
        s = get_session(self)
        if not s: return self._json(401, {"error": "non autenticato"})
        if s["level"] not in CARTA_LIVELLI: return self._json(403, {"error": "non disponibile per gli ospiti"})
        if not SENTINELLA.hostname: return self._json(404, {"error": "la sentinella non è installata"})
        puo = s["level"] in ("admin", "adult")
        if metodo == "GET":
            codice, v = sentinella()
        else:
            if not puo: return self._json(403, {"error": "la sentinella la accende un adulto"})
            d = self._read_json(); accendi = d.get("azione") == "accendi"
            if not accendi and d.get("azione") != "spegni": return self._json(400, {"error": "richiesta non valida"})
            try:
                codice, v = sentinella({"chi": s["display"], "fino": prossima(d.get("fino"))} if accendi else {}, accendi)
            except (AttributeError, TypeError, ValueError):
                return self._json(400, {"error": "ora non valida"})
        if not codice: return self._json(503, {"error": "la sentinella non risponde"})
        return self._json(codice, dict(v, puo=puo))

    def _movimenti(self):
        """Solo l'amministratore: dagli orari si intuiscono le abitudini di chi e' in casa."""
        s = get_session(self)
        if not s: return self._json(401, {"error": "non autenticato"})
        if s["level"] != "admin": return self._json(403, {"error": "non autorizzato"})
        if not SENTINELLA.hostname: return self._json(404, {"error": "i movimenti non vengono conservati"})
        g = re.fullmatch(r"giorni=(7|30|90)", urlparse(self.path).query or "giorni=7")
        if not g: return self._json(400, {"error": "richiesta non valida"})
        codice, v = movimenti(int(g.group(1)))
        return self._json(codice or 503, v if codice == 200 else {"error": "I movimenti non sono disponibili in questo momento."})

    # -------------------------------------------------- ricordi (M3)
    def _ricordi(self, metodo):
        """Ognuno vede e decide solo i propri: l'attore e' quello della sessione, mai del telefono."""
        s = get_session(self)
        if not s: return self._json(401, {"error": "non autenticato"})
        if s["level"] == "guest": return self._json(403, {"error": "non disponibile per gli ospiti"})
        try:
            c = http.client.HTTPConnection(MEM.hostname, MEM.port or 80, timeout=10)
            if metodo == "GET":
                c.request("GET", "/ricordi?actor=" + quote(s["profile"]))
            else:
                d = self._read_json()
                c.request("POST", "/ricordi", json.dumps({
                    "actor": s["profile"], "nome": s["display"], "azione": d.get("azione"),
                    "id": d.get("id"), "testo": d.get("testo"), "giorno": d.get("giorno"), "ora": d.get("ora")}), {"Content-Type": "application/json"})
            r = c.getresponse(); o = json.loads(r.read().decode("utf-8")); c.close()
            superati = o.pop("turni_superati", None)
            if superati:               # anche le conversazioni aperte smettono di rileggerli
                with SESSIONS_LOCK:
                    for x in SESSIONS.values():
                        if x["profile"] == s["profile"]:
                            x["togli"] = set(superati)
            return self._json(r.status, o)
        except (OSError, ValueError):
            return self._json(502, {"error": "memoria non raggiungibile"})

    # -------------------------------------------------- login
    def _login(self):
        d = self._read_json()
        key = str(d.get("profile", "")).strip()
        epoca = ACCESSI.epoca(key)
        prof = ACCESSI.verifica(key, d.get("pin"), self.client_address[0])
        if not prof:
            time.sleep(0.4)
            return self._json(401, {"error": "profilo o PIN non validi"})
        s = new_session(key, prof, epoca=epoca)
        ricordato = d.get("ricordami") is True and s["level"] != "guest"
        if ricordato:
            ricordato = ACCESSI.ricorda(s["token"], key, self.headers.get("User-Agent"), epoca)
        sys.stderr.write("[euri-svc] login %s (%s)%s\n" % (key, s["level"], " ricordato" if ricordato else ""))
        return self._json(200, {"token": s["token"], "profile": key, "ricordato": ricordato,
                                "display": s["display"], "level": s["level"]})

    def _logout(self):
        s = get_session(self)
        if s:
            ACCESSI.dimentica(s["token"])
            with SESSIONS_LOCK:
                SESSIONS.pop(s["token"], None)
        return self._json(200, {"ok": True})

    def _storia(self):
        """La conversazione da rimostrare riaprendo l'app. Gli ospiti sono persone diverse: niente."""
        s = get_session(self)
        if not s: return self._json(401, {"error": "non autenticato"})
        h = [] if s["level"] == "guest" else [
            {"role": m["role"], "content": m["content"]} for m in list(s["history"])]
        if voce.permessa(s) and not s["lock"].locked():       # la prima domanda a voce non aspetta la lettura delle regole
            threading.Thread(target=anticipa_conversazione, args=(s,), daemon=True).start()
        return self._json(200, {"messaggi": h, "level": s["level"], "display": s["display"], "voce": voce.permessa(s),
                                "configura": bool(CONFIGURA) and s["level"] == "admin"})

    def _utenti(self, metodo):
        """Solo l'amministratore. Ogni modifica richiede di nuovo il suo PIN: il telefono resta collegato."""
        s = get_session(self)
        if not s: return self._json(401, {"error": "non autenticato"})
        if s["level"] != "admin": return self._json(403, {"error": "non autorizzato"})
        if metodo == "POST":
            d = self._read_json()
            if not ACCESSI.verifica(s["profile"], d.get("mio_pin"), self.client_address[0]):
                raise Errore(403, "il tuo PIN non è giusto")
            epoca = s["epoca"]
            via = ACCESSI.gestisci(s["profile"], d.get("azione"), d, s["token"], epoca)
            if via:
                if via == s["profile"]:
                    s["epoca"] = epoca + 1  # ha appena dato il PIN: resta, salvo un'altra revoca nel frattempo
                chiudi_sessioni(via, tranne=s["token"])
            sys.stderr.write("[euri-svc] utenti: %s da %s\n" % (d.get("azione"), s["profile"]))
        return self._json(200, {"utenti": ACCESSI.elenco(), "io": s["profile"]})

    # -------------------------------------------------- voce
    def _voce_sessione(self):
        s = get_session(self)
        if not s: raise Errore(401, "non autenticato")
        if not voce.permessa(s): raise Errore(403, "voce non disponibile")
        return s

    def _voce(self, che):
        try:
            s = self._voce_sessione()
        except Errore:
            self.close_connection = True       # il corpo resta non letto
            raise
        if che == "testo":
            try: n = int(self.headers.get("Content-Length", 0) or 0)
            except ValueError: n = -1
            if not 44 < n <= voce.AUDIO_MAX:
                self.close_connection = True
                raise Errore(413, "registrazione troppo lunga o vuota")
            try: return self._json(200, {"testo": voce.trascrivi(self.rfile.read(n))})
            except (OSError, ValueError, LookupError, http.client.HTTPException):
                raise Errore(502, "non riesco ad ascoltare adesso")
        d = self._read_json()
        if che == "detto":
            v = s["detta"]
            if v and v.id == d.get("turno") and type(d.get("frasi")) is int: v.detto(d["frasi"])
            return self._json(200, {"ok": True})
        if s["detta"]: s["detta"].chiudi()
        threading.Thread(target=anticipa_casa, args=(s,), daemon=True).start()
        return self._json(200, {"ok": True})

    def _voce_frase(self):
        """Solo frasi che Euri ha appena scritto per questa sessione: si chiedono per numero, mai per testo."""
        try:
            s = self._voce_sessione(); q = parse_qs(urlparse(self.path).query); v = s["detta"]
            n = (q.get("n") or [""])[0]
            if not v or (q.get("turno") or [""])[0] != v.id or not re.fullmatch(r"[0-9]{1,3}", n) or int(n) >= len(v.frasi):
                raise Errore(404, "frase non trovata")
            a = voce.sintetizza(v.frasi[int(n)])
        except Errore as e:
            return self._json(e.codice, {"error": str(e)})
        except (OSError, http.client.HTTPException):
            return self._json(502, {"error": "non riesco a parlare adesso"})
        self.send_response(200); self.send_header("Content-Type", "audio/wav"); self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(a))); self.end_headers()
        try: self.wfile.write(a)
        except OSError: pass

    def _testo(self, delta, v=None):
        """Manda un pezzo di risposta; a voce, anche i numeri delle frasi pronte da ascoltare."""
        self._sse({"delta": delta})
        if v:
            for f in voce.frasi(delta):
                v.frasi.append(f); self._sse({"turno": v.id, "frase": len(v.frasi) - 1})

    # -------------------------------------------------- configurazione della casa (solo amministratore)
    def _configura(self, metodo, p):
        """La pagina non contiene nulla di riservato; i dati si', e li vede solo l'amministratore. Leggere Home Assistant
        e approvare la carta, che Euri usa subito con tutti, richiedono di nuovo il suo PIN."""
        if not CONFIGURA: return self._json(404, {"error": "not found"})
        from configura import servizio as cf
        if metodo == "GET" and p == "/configura":
            self.send_response(302); self.send_header("Location", "/configura/"); self.send_header("Content-Length", "0"); self.end_headers(); return
        nome = p[len("/configura"):]
        if metodo == "GET" and nome in cf.FILE:
            return self._file(os.path.join(cf.QUI, cf.FILE[nome][0]), cf.FILE[nome][1],
                              {"Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"})
        s = get_session(self)
        if not s or s["level"] != "admin":
            self.close_connection = True       # il corpo resta non letto
            return self._json(403 if s else 401, {"error": "La configurazione è riservata all'amministratore." if s else "Entra in Euri e poi riapri la configurazione dal menu."})
        app = configura_casa()
        if metodo == "GET":
            return self._json(200, app.vista()) if nome == "/api/stato" else self._json(404, {"error": "not found"})
        fai = {"/api/collega": app.collega, "/api/salva": app.salva, "/api/approva": app.approva}.get(nome)
        d = self._read_json(2000000)
        if not fai: raise Errore(404, "not found")
        if nome != "/api/salva":
            if nome == "/api/collega" and d.get("token") and not isinstance(self.connection, ssl.SSLSocket):
                raise Errore(400, "Per scrivere un token apri Euri dall'indirizzo sicuro (https).")
            if not ACCESSI.verifica(s["profile"], d.pop("mio_pin", None), self.client_address[0]):
                raise Errore(403, "il tuo PIN non è giusto")
            sys.stderr.write("[euri-svc] configurazione: %s da %s\n" % (nome.rsplit("/", 1)[1], s["profile"]))
        try:
            with app.a.blocco: r = fai(d)
        except cf.Errore as e: raise Errore(400, str(e))
        except OSError: raise Errore(500, "Non riesco a scrivere sul disco. Riprova.")
        except (ValueError, KeyError, TypeError, AttributeError): raise Errore(400, "Dati non validi: non ho salvato nulla.")
        return self._json(200, r)

    # -------------------------------------------------- stato di Euri
    def _status(self):
        return self._json(200, ATTIVITA.stato())

    # -------------------------------------------------- chat (SSE, streaming + stop)
    def _sse_open(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()

    def _sse(self, obj):
        self.wfile.write(b"data: " + json.dumps(obj).encode("utf-8") + b"\n\n")
        self.wfile.flush()

    def _chat(self):
        s = get_session(self)
        if not s:
            return self._json(401, {"error": "non autenticato"})
        d = self._read_json()
        msg = str(d.get("message", "")).strip()
        if not msg:
            return self._json(400, {"error": "messaggio vuoto"})
        if not s["lock"].acquire(blocking=False):
            return self._json(409, {"error": "un turno e' gia' in corso per questa sessione"})
        acc = ""
        arrivo = time.time()
        reg = {"via": "errore"}        # registro del percorso: numeri e nomi di regole, mai il testo
        testimone = True
        v = inizio = None
        if s["detta"]: s["detta"].chiudi()     # l'ultima detta a voce entra nella conversazione, anche se adesso si scrive
        if d.get("voce") is True and voce.permessa(s):
            v = s["detta"] = voce.Turno(lambda *x: remember(s, x[0], x[1], x[2], x[3], x[4]))
            inizio, s["inizio"] = s["inizio"], None
            if inizio and not (arrivo - inizio["t"] < voce.FRESCA and inizio["pronto"].wait(3) and inizio["casa"]): inizio = None
        scrivi_scambio = v.finisci if v else lambda *x: remember(s, *x)
        fatto = False                  # lo scambio si ricorda una volta sola, comunque vada la consegna
        try:                           # da qui in poi il blocco si rilascia sempre
            s["stopped"] = False
            self._sse_open()
            s["history"][:] = senza_superati(s["history"], s["togli"])
            diretta = risposta_tempo(msg, arrivo)      # "che ore sono?": risponde l'orologio
            if diretta:
                reg = {"via": "orologio"}
                fatto = True           # e' gia' intera: si ricorda prima di consegnarla
                scrivi_scambio(msg, diretta, "stop", arrivo, True)
                self._testo(diretta, v)
                self._sse({"done": True, "finish": "stop"})
                return
            casa = ricordi = serie = None
            oggetti = {}
            famiglia = s.get("level") in CARTA_LIVELLI       # agli ospiti nulla della casa: non si chiede nemmeno
            # M2: recupero dual-channel; percorso A: analisi storica deterministica. Entrambi in
            # sola lettura e fail-open. L'ordine dei blocchi decide la precedenza.
            if famiglia:
                casa = inizio["casa"] if inizio else fetch_casa()
                if RECALL_ON:
                    ricordi = mem_get_recall(s["profile"], msg)
                prima = domande_recenti(s["history"], time.time())
                if SERIE_ON:
                    serie = mem_get_serie(msg, prima=prima)
                    s["capacita"] = (serie or {}).get("capacita")
                oggetti = fetch_oggetti(msg, prima, richiesta=(serie or {}).get("richiesta")) or {}
            testimone = not (serie or {}).get("memoria")
            reg = dict((serie or {}).get("percorso") or {"via": "ospite" if not famiglia else "storico non raggiungibile" if SERIE_ON else "conversazione"},
                       stato_casa=bool(casa), oggetti=len(oggetti.get("oggetti") or ()), schede=oggetti.get("schede"), scadute=oggetti.get("scadute"), senza_scheda=len(oggetti.get("senza_scheda") or ()),
                       ricordi=[len((ricordi or {}).get(k) or ()) for k in ("fatti", "verbatim")], preparato=round(time.time() - arrivo, 2))
            diretta = risposta_elenco(oggetti) or risposta_capacita(serie)
            if diretta:
                reg["via"] = "risposta del codice"
                fatto = True           # e' gia' intera: si ricorda prima di consegnarla
                scrivi_scambio(msg, diretta, "stop", arrivo, testimone)
                self._testo(diretta, v)
                self._sse({"done": True, "finish": "stop"})
                return
            c_e, guardia = sentinella() if famiglia else (0, {})
            messages = componi_messaggi(s["history"], msg, casa, ricordi, serie, inizio["t"] if inizio else arrivo, oggetti.get("blocco"), oggetti.get("blocco_schede"), oggetti.get("blocco_scadute"),
                                        provenienza(oggetti, ricordi, s["history"], s["level"] == "guest") if (serie or {}).get("memoria") else None, carta_casa(s["level"]), anticipata=bool(inizio), a_voce=bool(v), ospite=not famiglia, guardia=blocco_sentinella(guardia))
            # cio' che il modello ha visto davvero, non cio' che era disponibile
            reg.update(stato_casa=any("STATO CASA (sola lettura" in m["content"] for m in messages if m["role"] == "system"),
                       messaggi=len(messages), caratteri=sum(len(m["content"]) for m in messages))
            req = {"messages": messages, "max_tokens": MAXTOK, "enable_thinking": False,
                   "stream": True, "profile": "conversation", "temperature": TEMP_CHAT, "conversazione": s["posto"]}
            if serie and serie.get("blocco"):
                req["max_tokens"] = MAXTOK_DATI
                req["temperature"] = TEMP_DATI        # qui si riportano numeri, non si inventa
            elif (ricordi or {}).get("chiede_ricordo"):
                req["temperature"] = TEMP_DATI        # nomi e titoli dei ricordi: copiati, non creati
            body = json.dumps(req).encode("utf-8")
            up = http.client.HTTPConnection(STRATA.hostname, STRATA.port or 80, timeout=600)
            up.request("POST", "/v1/chat/completions", body=body,
                       headers={"Content-Type": "application/json"})
            s["upstream"] = up
            resp = up.getresponse()
            finish = None                             # finche' il modello non dice di aver finito
            filtro = Filtro(ONESTA if c_e != 200 else ONESTA_SPENTA if not guardia.get("attiva") else
                            "La sentinella è accesa fino alle %s e controlla solo: %s." % (guardia.get("fino_ora"), ", ".join(guardia.get("sensori") or ())),
                            bool(guardia.get("attiva") and guardia.get("collegata")))   # frasi intere, senza promesse che non puo' mantenere
            while True:
                # interruzione: il flag arriva da /api/chat/stop; i token arrivano ogni ~70ms,
                # quindi usciamo entro un token. Chiudendo poi l'upstream, lo shim fa STOP.
                if s["stopped"]:
                    finish = "cancel"; break
                line = resp.readline()
                if not line:
                    break
                line = line.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    finish = finish or "stop"
                    break
                try:
                    o = json.loads(payload)
                    ch = o["choices"][0]
                    delta = (ch.get("delta") or {}).get("content") or ""
                    if delta:
                        delta = filtro.dai(delta)
                    if delta:
                        acc += delta
                        self._testo(delta, v)
                    if ch.get("finish_reason"):
                        finish = ch["finish_reason"]
                except (ValueError, KeyError, IndexError):
                    continue
            if s["stopped"]:
                finish = "cancel"
            finish = finish or "error"                # flusso finito a meta': non e' una risposta conclusa
            resto = filtro.chiudi(interrotta=finish != "stop")
            if resto:
                acc += resto
                self._testo(resto, v)
            if filtro.tolte:
                sys.stderr.write("[euri-svc] promesse %s: %d\n" % ("precisate" if filtro.di_guardia else "tolte", len(filtro.tolte)))
            # igiene cronologia: niente risposte troncate/degenerate; history limitata
            fatto = True
            scrivi_scambio(msg, acc, finish, arrivo, testimone)
            self._sse({"done": True, "finish": finish})
            sys.stderr.write("[euri-svc] chat %s: %d char, finish=%s\n" % (s["profile"], len(acc), finish))
            reg.update(risposta=len(acc), finish=finish)
        except Exception as ex:
            # client o upstream caduti: se era uno STOP, lo abbiamo gestito; chiudo pulito. Chiudere il
            # collegamento mentre si legge puo' dare anche errori che non sono di rete.
            if not isinstance(ex, OSError) and not s["stopped"]:
                sys.stderr.write("[euri-svc] chat: errore %s\n" % type(ex).__name__)
            if acc and not fatto:
                scrivi_scambio(msg, acc, "cancel" if s["stopped"] else "error", arrivo, testimone)
            try: self._sse({"done": True, "finish": "cancel" if s["stopped"] else "error"})
            except OSError: pass
        finally:
            try:
                if s["upstream"]: s["upstream"].close()
            except Exception: pass
            s["upstream"] = None
            registra(s, arrivo, reg)
            s["lock"].release()
            if v: threading.Thread(target=anticipa_conversazione, args=(s, v), daemon=True).start()

    def _chat_stop(self):
        s = get_session(self)
        if not s:
            return self._json(401, {"error": "non autenticato"})
        s["stopped"] = True
        up = s.get("upstream")
        if up is not None:
            # chiude l'upstream -> lo shim vede la disconnessione -> STOP (anche in prefill)
            try: up.close()
            except Exception: pass
        return self._json(200, {"stopped": True})

    # -------------------------------------------------- statici (web app)
    def _serve_static(self, path):
        rel = "index.html" if path in ("", "/") else path.lstrip("/")
        full = os.path.abspath(os.path.join(WEBAPP, rel))
        if not full.startswith(WEBAPP) or not os.path.isfile(full):
            return self._json(404, {"error": "not found"})
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if full.endswith(".webmanifest"): ctype = "application/manifest+json"
        return self._file(full, ctype)

    def _file(self, full, ctype, altre=None):
        try:
            with open(full, "rb") as f: data = f.read()
        except OSError:
            return self._json(404, {"error": "not found"})
        self.send_response(200)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith("text/") or "json" in ctype or "javascript" in ctype else ""))
        for k, x in (altre or {}).items(): self.send_header(k, x)
        self.send_header("Cache-Control", "no-cache")       # dopo un aggiornamento l'app non resta vecchia
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try: self.wfile.write(data)
        except OSError: pass


class Sicuro(ThreadingHTTPServer):
    """La stessa Euri su https, senza cui il telefono non concede il microfono. Risponde solo alla rete di casa."""
    daemon_threads = True

    def __init__(self, dove, certificato, chiave, rete):
        self.rete = ipaddress.ip_network(rete)
        c = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); c.minimum_version = ssl.TLSVersion.TLSv1_2
        c.load_cert_chain(certificato, chiave)
        ThreadingHTTPServer.__init__(self, dove, H)
        # la stretta di mano avviene nel filo di chi si collega: uno lento non ferma gli altri
        self.socket = c.wrap_socket(self.socket, server_side=True, do_handshake_on_connect=False)

    def verify_request(self, richiesta, da):
        return ipaddress.ip_address(da[0]) in self.rete

    def handle_error(self, richiesta, da):
        e = sys.exc_info()[1]
        if not isinstance(e, OSError):          # ssl.SSLError compreso: chi non si fida del certificato chiude, e va bene
            sys.stderr.write("[euri-svc] https: %s\n" % type(e).__name__)


def main():
    mimetypes.add_type("application/javascript", ".js")
    sys.stderr.write("[euri-svc] Euri Home service su http://%s:%d  (shim: %s)\n" % (
        HOST, PORT, STRATA.geturl()))
    sys.stderr.write("[euri-svc] webapp: %s  profili: %s\n" % (WEBAPP, PROFILES_FILE))
    sys.stderr.flush()
    threading.Thread(target=riprova_sempre, daemon=True).start()
    if TLS_CERT:
        s = Sicuro((os.environ.get("EURI_TLS_HOST", "0.0.0.0"), TLS_PORTA),
                   TLS_CERT, os.environ["EURI_TLS_CHIAVE"], os.environ["EURI_TLS_RETE"])
        threading.Thread(target=s.serve_forever, daemon=True).start()
    ThreadingHTTPServer((HOST, PORT), H).serve_forever()


if __name__ == "__main__":
    main()
