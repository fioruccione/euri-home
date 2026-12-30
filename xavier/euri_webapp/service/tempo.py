#!/usr/bin/env python3
"""Data e ora per Euri (stdlib, Python 3.8). I fatti temporali li decide il codice, non il modello."""
import re, time
from datetime import date, datetime, timedelta

GIORNI = ("lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica")
MESI = ("gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto",
        "settembre", "ottobre", "novembre", "dicembre")
FESTE = {(1, 1): "Capodanno", (1, 6): "l'Epifania", (4, 25): "la Festa della Liberazione",
         (5, 1): "la Festa dei lavoratori", (6, 2): "la Festa della Repubblica", (8, 15): "Ferragosto",
         (10, 4): "San Francesco", (11, 1): "Ognissanti", (12, 8): "l'Immacolata",
         (12, 24): "la vigilia di Natale", (12, 25): "Natale", (12, 26): "Santo Stefano",
         (12, 31): "San Silvestro"}


def pasqua(a):
    """Domenica di Pasqua (algoritmo gregoriano anonimo)."""
    b, c, d = a % 19, a // 100, a % 100
    e = (19 * b + c - c // 4 - (c - (c + 8) // 25 + 1) // 3 + 15) % 30
    f = (32 + 2 * (c % 4) + 2 * (d // 4) - e - d % 4) % 7
    g = (b + 11 * e + 22 * f) // 451
    h = e + f - 7 * g + 114
    return date(a, h // 31, h % 31 + 1)


def festa(g):
    p = pasqua(g.year)
    return {p: "Pasqua", p + timedelta(1): "Pasquetta"}.get(g) or FESTE.get((g.month, g.day))


def data_estesa(g):
    return "%s %d%s %s %d" % (GIORNI[g.weekday()], g.day, "º" if g.day == 1 else "", MESI[g.month - 1], g.year)


def momento(h):
    return "notte" if h < 6 else "mattina" if h < 13 else "pomeriggio" if h < 18 else "sera"


def durata(s):
    m = int(s // 60)
    if m < 1:
        return "meno di un minuto"
    if m < 60:
        return "1 minuto" if m == 1 else "%d minuti" % m
    h = m // 60
    if h < 24:
        return "circa 1 ora" if h == 1 else "circa %d ore" % h
    return "1 giorno" if h < 48 else "%d giorni" % (h // 24)


_NON_FESTIVI = {(12, 24), (12, 31)}


def giorno(g):
    """Data con giorno della settimana ed eventuale ricorrenza, tutto sulla stessa riga."""
    f = festa(g)
    if not f:
        return data_estesa(g)
    return "%s (%s, %s)" % (data_estesa(g), f, "non festivo" if (g.month, g.day) in _NON_FESTIVI else "giorno festivo")


def prossime_feste(g, n=2):
    out, k = [], 1
    while len(out) < n:
        d = g + timedelta(k)
        if festa(d) and (d.month, d.day) not in _NON_FESTIVI:
            out.append("%s, %s, %s" % (festa(d), data_estesa(d), "domani" if k == 1 else "tra %d giorni" % k))
        k += 1
    return out


def blocco_tempo(now, ultimo=None):
    """Data e ora di questo messaggio e distanza dal precedente (ultimo = epoch, o None).
    Un fatto per riga, col giorno della settimana: in una frase unica il modello li scambia."""
    d = datetime.fromtimestamp(now); g = d.date()
    r = ["DATA E ORA DI ADESSO (dal tuo orologio di sistema, sincronizzato: valori esatti)",
         "- ora: %s, %s" % (d.strftime("%H:%M"), momento(d.hour)),
         "- oggi: " + giorno(g),
         "- ieri: " + data_estesa(g - timedelta(1)),
         "- domani: " + giorno(g + timedelta(1)),
         ] + ["- prossima festa: " + x for x in prossime_feste(g)]
    if ultimo and 0 < ultimo <= now:
        p = datetime.fromtimestamp(ultimo); n = (g - p.date()).days
        r.append("- messaggio precedente: %s%s alle %s, %s fa" % (
            "oggi, " if n == 0 else "ieri, " if n == 1 else "", data_estesa(p.date()), p.strftime("%H:%M"),
            durata(now - ultimo)))
    r.append("Gli orari citati nei messaggi precedenti sono passati. Usa data e ora quando servono alla "
             "risposta, copiandole da qui, senza ripeterle ogni volta.")
    return "\n".join(r)


# "Che ore sono?", "Che giorno è oggi?": solo la domanda secca; tutto il resto va al modello.
_ORA = r"(?:che or[ae] (?:sono|è|e'|e)|l'ora(?: esatta)?)"
_GIORNO = (r"(?:(?:in )?che giorno (?:è|e'|e|siamo)|che data (?:è|e'|e|abbiamo)|quanti ne abbiamo|"
           r"la data(?: di oggi)?|(?:il )?giorno)")
_CODA = r"(?: (?:adesso|ora|oggi|di oggi|euri|per favore))*"
_RE_DOMANDA = re.compile(
    r"^(?:(?:ciao|ehi|hey|scusa|senti|ma|e|euri|adesso|ora|oggi) )*"
    r"(?:(?:mi (?:sai dire|puoi dire|dici)|sai(?: dirmi)?|dimmi|puoi dirmi) )?"
    r"(?P<a>%s|%s)%s(?: (?:e|di) (?P<b>%s|%s)%s)?$" % (_ORA, _GIORNO, _CODA, _ORA, _GIORNO, _CODA), re.I)


def _domanda_secca(msg):
    t = re.sub(r"[\s,.;:!?]+", " ", (msg or "").replace("’", "'")).strip()
    return _RE_DOMANDA.match(t)


_RE_MANCA = re.compile(r"^(?:(?:ciao|euri|ma|e|scusa) )*(?:quant[io] (?:giorni )?manca(?:no)?|fra quant[io](?: giorni)? (?:è|e'|e)|"
                       r"tra quant[io](?: giorni)? (?:è|e'|e)) (?:(?:ad|a|al|alla|all'|la) ?)?"
                       r"(capodanno|natale|pasqua|pasquetta|befana|epifania|ferragosto|santo stefano)$", re.I)


def _manca(msg, g):
    """"Quanti giorni mancano a Capodanno?": conto fatto sul calendario."""
    m = _RE_MANCA.match(re.sub(r"[\s,.;:!?]+", " ", (msg or "").replace("’", "'")).strip())
    if not m:
        return None
    nome = m.group(1).lower().replace("befana", "epifania")
    k = next(k for k in range(0, 800) if nome in (festa(g + timedelta(k)) or "").lower()
             and "vigilia" not in festa(g + timedelta(k)))
    chi = m.group(1).capitalize() if nome != "santo stefano" else "Santo Stefano"
    if k == 0:
        return "%s è oggi, %s!" % (chi, data_estesa(g))
    return "%s: %s è %s." % ("Manca 1 giorno" if k == 1 else "Mancano %d giorni" % k, chi, data_estesa(g + timedelta(k)))


def risposta_tempo(msg, now):
    m = _domanda_secca(msg)
    if not m:
        return _manca(msg, datetime.fromtimestamp(now).date())
    d = datetime.fromtimestamp(now); g = d.date()
    parti = [p for p in (m.group("a"), m.group("b")) if p]
    ora = any(re.match(_ORA + "$", p, re.I) for p in parti)
    giorno = any(not re.match(_ORA + "$", p, re.I) for p in parti)
    f = festa(g)
    oggi = data_estesa(g) + (", %s" % f if f else "")
    if ora:
        o = "Mezzanotte" if d.hour == 0 and d.minute == 0 else d.strftime("%H:%M")
        testa = "È mezzanotte" if o == "Mezzanotte" else ("È l'%s" if d.hour == 1 else "Sono le %s") % (
            "%d:%02d" % (d.hour, d.minute))
        return testa + (" di %s." % oggi if giorno else ".")
    return "Oggi è %s." % oggi


# "domani" scritto ieri e' oggi: il giorno vero lo calcola il codice, il modello lo sbaglia.
_RE_RELATIVI = re.compile(r"\b(dopodomani|domani|domattina|oggi|stasera|stamattina|stamani|stanotte|ieri|l'altro ieri|"
                          r"questa (?:mattina|sera|notte)|questo pomeriggio)\b", re.I)
_SPOSTA = {"dopodomani": 2, "domani": 1, "domattina": 1, "ieri": -1, "l'altro ieri": -2}


def _rispetto_a_oggi(g, oggi):
    n = (g - oggi).days
    return {0: "OGGI", 1: "domani", -1: "ieri"}.get(n) or ("tra %d giorni" % n if n > 0 else "%d giorni fa" % -n)


def giorno_relativo(g, oggi):
    r = _rispetto_a_oggi(g, oggi)
    return data_estesa(g).rsplit(" ", 1)[0] + (" %d" % g.year if g.year != oggi.year else "") + (
        ", cioè %s" % r if r else "")


def date_vere(testo, quando, now):
    """[('domani', 'sabato 26 dicembre, cioè OGGI')] per le parole di tempo di un testo scritto allora.
    Vuota se il testo e' di oggi: li' le parole valgono gia'."""
    allora, oggi = datetime.fromtimestamp(quando).date(), datetime.fromtimestamp(now).date()
    if allora == oggi:
        return []
    out = {}
    for m in _RE_RELATIVI.finditer((testo or "").replace("’", "'")):
        p = m.group(1).lower()
        g = allora + timedelta(_SPOSTA.get(p, 0))
        out.setdefault(p, giorno_relativo(g, oggi) + (
            ": programma di oggi, forse ancora da fare" if g == oggi else " (GIA' PASSATO)" if g < oggi else ""))
    return list(out.items())


def nota_date(testo, quando, now):
    d = date_vere(testo, quando, now)
    return " [%s]" % "; ".join("«%s» = %s" % x for x in d) if d else ""


_RE_OROLOGIO = re.compile(r"orologio|calendario|che or[ae]\b|\bdata\b.{0,12}\bora\b|\bl'ora\b|che giorno|"
                          r"senso del tempo|dato temporale|la data\b", re.I)
_RE_NON = re.compile(r"\bnon\b|\bné\b|\bsenza\b|\bsolo se\b|\bmi serve\b|mancan", re.I)


def nega_tempo(testo):
    """True se una vecchia risposta dice di non conoscere data o ora (limite superato)."""
    return any(_RE_OROLOGIO.search(f) and _RE_NON.search(f)
               for f in re.split(r"(?<=[.!?;])\s+|\n+", (testo or "").replace("’", "'")))


# "Adesso sono le 21:07": ora dettata dall'utente, gia' superata al messaggio dopo.
_RE_DETTATA = re.compile(r"^(?:adesso |ora |guarda che |euri,? )*(?:sono le|è l'una|è l'1)\b.{0,60}$", re.I)


def storia_senza_tempo_vecchio(history):
    """Toglie dal contesto (mai dall'archivio) gli scambi che negano l'orologio e le domande secche
    sull'ora: la risposta di allora oggi e' falsa."""
    out = []
    for h in history:
        if h["role"] == "assistant" and out and out[-1]["role"] == "user" and (
                nega_tempo(h["content"]) or _RE_MANCA.match(out[-1]["content"].strip(" ?!.")) or _domanda_secca(out[-1]["content"])
                or _RE_DETTATA.match(out[-1]["content"].replace("’", "'").strip())):
            out.pop(); continue
        out.append(h)
    return out
