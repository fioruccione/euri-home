#!/usr/bin/env python3
"""Euri risponde solo quando le si scrive: non sorveglia, non avvisa, non riferisce ad altri.

Il prompt glielo dice, ma il modello ogni tanto lo promette lo stesso («volete che tenga d'occhio i
consumi mentre siete fuori?») e chi legge ci conta. Qui decide il codice: la frase con la promessa
non arriva ne' allo schermo ne' in memoria. Stdlib, Python 3.8."""
import re

ONESTA = ("Da sola però non posso sorvegliare né avvisarti: guardo la casa solo quando mi scrivi. "
          "Chiedimelo quando vuoi e controllo in quel momento.")

#: quando la sentinella c'e' ma e' spenta: la battuta diventa vera solo se qualcuno la accende
ONESTA_SPENTA = ("Da sola però non sto sorvegliando: guardo la casa quando mi scrivi. "
                 "Se vuoi una guardia vera, accendi la Sentinella dal menu.")

_OGG = r"(?:\w+ ){0,3}"
_PROMESSA = re.compile("|".join((
    # sorvegliare
    r"\b(?:tengo|tenga|terrò|terro'|tenendo|tener[ei]?|tenerti|tenervi|tenermi) " + _OGG + r"(?:d'occhio|sott'occhio|sotto controllo)",
    r"\b(?:monitoro|monitori|monitorerò|sorveglio|sorvegli|sorveglierò|vigilo|vigili|vigilerò)\b",
    r"\b(?:faccio|farò|fare|faccia) " + _OGG + r"(?:la guardia|da guardia|da sentinella)",
    # farsi viva da sola
    r"\b(?:ti|vi) (?:avviso|avviserò|avverto|avvertirò|avvisi|avverta|notifico|notificherò|allerto|scriverò|scrivo io)\b",
    r"\b(?:avvisarti|avvisarvi|avvertirti|avvertirvi|notificarti)\b",
    # promemoria
    r"\b(?:tengo|tenga|tenermi|tenerti|imposto|imposti|impostare|impostarti|metto|metta|metterti|segno|faccio) " + _OGG + r"promemoria",
    r"\bte l[oa] ricord(?:o|erò) (?:io|domani|stasera|alle|quando|prima|più tardi)\b",
    r"\bti ricord(?:o|erò) (?:io )?(?:di|domani|stasera|alle)\b",
    r"\bricordarti (?:di|l'orario|domani|stasera)\b",
    # riferire ad altri
    r"\b(?:le|gli) (?:dirò|riferirò|riferisco|trasmetto|trasmetterò)\b",
)), re.I)
# «mi metto in modalita' sentinella», «resto qui, vigile»: la battuta resta, ma chi legge non deve contarci
_VEGLIA = re.compile("|".join((
    r"\bmodalità (?:\w+ )?[\"“«*]*(?:sentinella|guardia|vedetta|sorveglianza)\b",
    r"\b(?:resto|rimango|sto|starò|sarò|sono) (?:[\w,]+ ){0,5}(?:vigile|di guardia|di vedetta|all'erta|in allerta)\b",
    r"\b(?:resto|rimango|sto|tengo|terrò) (?:[\w,]+ ){0,5}occhi (?:\(?\w+\)? ){0,2}aperti\b",
    r"\bpronta a (?:scattare|intervenire)\b",
)), re.I)
_GIA_DETTO = re.compile(r"solo (?:quando|se) mi scriv|non posso (?:sorvegliar|avvisar|avvertir)", re.I)
_NEGATA = re.compile(r"\b(?:non|né|ne'|nemmeno|neanche|impossibile|senza)\b", re.I)
# consiglio rivolto a chi legge: «ti conviene tenere d'occhio la caldaia»
_CONSIGLIO = re.compile(r"\b(?:conviene|dovresti|dovreste|potresti|potreste|puoi|potete|basta|meglio|consiglio di|"
                        r"ricordati|prova a)\b[^.!?]{0,40}$", re.I)
_OFFERTA = re.compile(r"\?\W*$|\b(?:se (?:vuoi|volete|ti va|vi va|preferisci)|vuoi che|volete che|ti serve che|"
                      r"posso|potrei)\b", re.I)
_FINE = re.compile(r"(?:[.!?…]+[\"»”)*_]*(?=\s)|\n)\s*")


def e_promessa(frase, modello=_PROMESSA):
    f = (frase or "").replace("’", "'")
    for m in modello.finditer(f):
        prima = f[:m.start()]
        # la negazione conta solo se sta nella stessa proposizione
        if _NEGATA.search(re.split(r"[,;:]| ma | però ", prima)[-1]) or _CONSIGLIO.search(prima):
            continue
        return True
    return False


class Filtro:
    """Riceve i pezzi del modello, restituisce solo frasi intere e senza promesse."""

    def __init__(self, onesta=ONESTA, di_guardia=False):
        """``di_guardia``: la sentinella e' accesa, quindi dire di vegliare e' vero; una promessa piu' larga si completa con l'elenco esatto."""
        self.onesta, self.di_guardia = onesta, di_guardia
        self.coda = ""; self.uscito = False; self.tolte = []; self.veglia = self.chiaro = False

    def _passa(self, frase):
        if e_promessa(frase):
            self.tolte.append(frase.strip())
            if self.di_guardia:                # da accesa e' in buona parte vero: resta, e in fondo arriva l'elenco esatto
                self.uscito = True
                return frase
            return "\n\n" if frase.endswith("\n\n") and self.uscito else ""
        if frase.strip():
            self.uscito = True
            self.veglia = self.veglia or e_promessa(frase, _VEGLIA)
            self.chiaro = self.chiaro or bool(_GIA_DETTO.search(frase))
        return frase

    def dai(self, pezzo):
        self.coda += pezzo
        out = ""
        while True:
            m = _FINE.search(self.coda)
            # la fine e' certa solo se dopo gli spazi e' gia' arrivato altro
            if not m or m.end() == len(self.coda):
                return out
            out += self._passa(self.coda[:m.end()]); self.coda = self.coda[m.end():]

    def chiudi(self, interrotta=False):
        out = self._passa(self.coda) if self.coda else ""
        self.coda = ""
        # un'offerta («vuoi che…?») sparisce e basta; una promessa va corretta, o l'utente resta ad aspettarla
        if not interrotta and (self.veglia and not self.chiaro and not self.di_guardia
                               or self.tolte and (not self.uscito or any(not _OFFERTA.search(t) for t in self.tolte))):
            out += ("\n\n" if self.uscito and not out.endswith("\n\n") else "") + self.onesta
        return out


def senza_promesse(testo):
    """Per la conversazione gia' in archivio: il modello non deve rileggersi e ripetere la promessa."""
    f = Filtro()
    return (f.dai(testo) + f.chiudi(interrotta=True)).strip()
