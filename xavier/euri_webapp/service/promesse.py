#!/usr/bin/env python3
"""Euri risponde solo quando le si scrive: non sorveglia, non avvisa, non riferisce ad altri.

Il prompt glielo dice, ma il modello ogni tanto lo promette lo stesso («volete che tenga d'occhio i
consumi mentre siete fuori?») e chi legge ci conta. Qui decide il codice: la frase con la promessa
non arriva ne' allo schermo ne' in memoria. Stdlib, Python 3.8."""
import re

ONESTA = ("Da sola però non posso sorvegliare né avvisarti: guardo la casa solo quando mi scrivi. "
          "Chiedimelo quando vuoi e controllo in quel momento.")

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
_NEGATA = re.compile(r"\b(?:non|né|ne'|nemmeno|neanche|impossibile|senza)\b", re.I)
# consiglio rivolto a chi legge: «ti conviene tenere d'occhio la caldaia»
_CONSIGLIO = re.compile(r"\b(?:conviene|dovresti|dovreste|potresti|potreste|puoi|potete|basta|meglio|consiglio di|"
                        r"ricordati|prova a)\b[^.!?]{0,40}$", re.I)
_OFFERTA = re.compile(r"\?\W*$|\b(?:se (?:vuoi|volete|ti va|vi va|preferisci)|vuoi che|volete che|ti serve che|"
                      r"posso|potrei)\b", re.I)
_FINE = re.compile(r"(?:[.!?…]+[\"»”)*_]*(?=\s)|\n)\s*")


def e_promessa(frase):
    f = (frase or "").replace("’", "'")
    for m in _PROMESSA.finditer(f):
        prima = f[:m.start()]
        # la negazione conta solo se sta nella stessa proposizione
        if _NEGATA.search(re.split(r"[,;:]| ma | però ", prima)[-1]) or _CONSIGLIO.search(prima):
            continue
        return True
    return False


class Filtro:
    """Riceve i pezzi del modello, restituisce solo frasi intere e senza promesse."""

    def __init__(self):
        self.coda = ""; self.uscito = False; self.tolte = []

    def _passa(self, frase):
        if e_promessa(frase):
            self.tolte.append(frase.strip())
            return "\n\n" if frase.endswith("\n\n") and self.uscito else ""
        if frase.strip():
            self.uscito = True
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
        if not interrotta and self.tolte and (not self.uscito or any(not _OFFERTA.search(t) for t in self.tolte)):
            out += ("\n\n" if self.uscito and not out.endswith("\n\n") else "") + ONESTA
        return out


def senza_promesse(testo):
    """Per la conversazione gia' in archivio: il modello non deve rileggersi e ripetere la promessa."""
    f = Filtro()
    return (f.dai(testo) + f.chiudi(interrotta=True)).strip()
