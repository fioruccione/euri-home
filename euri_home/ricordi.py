"""M3 in casa: cerca i fatti nei turni della persona, li propone, e solo la persona li conferma.

- ``prepara`` / ``raccogli``: il modello lavora fuori dal thread dello store (sqlite resta su un solo
  thread); il controllo e il salvataggio li fa il codice, qui;
- un candidato si salva ``probable`` e da verificare, e resta fuori dal contesto di Euri;
- la conferma e' un turno della persona usato come prova ``user_confirmation``: la promozione la decide
  lo store con le sue regole, non questo modulo;
- «non ricordarlo» mette in quarantena: non si usa piu' e non viene riproposto. Non e' l'erasure.

Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import datetime as _dt
import itertools
import json
import threading
import time
import uuid

from euri_core.continuity import SESSIONE_RICORDI
from euri_core.contracts import Evidence, MemoryRecord, Provenance, Turn
from euri_core.estrazione import (
    SCHEMA, altri_autori, contenuto, controlla, messaggi_per_modello, simili,
)
from euri_core.ports import LLMMessage
from euri_home.llm_openai import LLMConfig, LLMInvalidOutput, OpenAILLM

BLOCCO = 24                # turni per richiesta al modello
RITARDO = 7 * 86400.0      # quanto puo' tardare un messaggio a entrare in archivio
_GIORNI = "lunedì martedì mercoledì giovedì venerdì sabato domenica".split()
_MESI = "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre dicembre".split()
MAX_TURNI = 600            # per giro: il resto al giro dopo


def impegno(testo: str, giorno: str, ora: str = "") -> tuple[str, dict, float]:
    """(contenuto, flags, scadenza) di un ricordo con una data. Il giorno sta anche nel testo, cosi' la ricerca lo trova e due
    impegni uguali in giorni diversi restano due. Scade alla fine del giorno dopo: «com'e' andata ieri?» ha ancora risposta."""
    g = _dt.date.fromisoformat(giorno); o = _dt.time.fromisoformat(ora) if ora else _dt.time()
    def ts(d, t=_dt.time()): return _dt.datetime.combine(d, t).timestamp()
    un = _dt.timedelta(1)
    quando = "%s %d %s %d%s" % (_GIORNI[g.weekday()], g.day, _MESI[g.month - 1], g.year, ", ore " + ora if ora else "")
    return ("%s (%s)" % (testo.rstrip(" ."), quando),
            {"event_start": ts(g, o), "event_end": ts(g + un), "impegno": {"testo": testo, "giorno": giorno, "ora": ora}}, ts(g + un + un))


def cliente(url: str):
    """Funzione messaggi -> proposte, con l'unico client che nel progetto puo' scrivere al modello."""
    llm = OpenAILLM(LLMConfig(base_url=url, api_key_file=None, chat_template_kwargs={"enable_thinking": False}))

    def chiedi(messaggi: list[dict]) -> list:
        try:
            r = llm.complete([LLMMessage(m["role"], m["content"]) for m in messaggi], max_tokens=1800,
                             json_schema=SCHEMA, timeout_s=300.0)
        except LLMInvalidOutput:         # un blocco illeggibile non deve fermare tutti i giri futuri
            return []
        return json.loads(r.text)["fatti"]
    return chiedi


class Ricordi:
    def __init__(self, store, scope, *, famiglia=(), chiedi=None, orologio=time.time):
        self.store, self.scope, self.famiglia = store, scope, tuple(famiglia)
        self.chiedi, self.ora = chiedi, orologio
        self._lock = threading.Lock(); self._lavori: dict[str, dict] = {}

    # ------------------------------------------------------------- lettura
    def _mie(self, attore):
        return [(m, m.flags) for m in self.store.memorie_di(attore, scope=self.scope)
                if m.provenance.source == "conversation"]

    def elenco(self, attore: str) -> dict:
        self.raccogli(attore)
        da, ok = [], []
        for m, _ in self._mie(attore):
            if m.status != "active" or self._scaduto(m):
                continue
            t = next((e for e in m.evidence if e.kind == "turn"), None)
            i = m.flags.get("impegno") or {}
            (da if m.requires_verification else ok).append({
                **{k: i[k] for k in ("giorno", "ora") if i},
                "id": m.id, "fatto": i.get("testo") or m.content, "citazione": t.quote if t else None,
                "quando": t.observed_at if t else m.created_at})
        with self._lock:
            w = self._lavori.get(attore)
            stato = {"in_corso": bool(w and not w["finito"]), "fatti": w["fatti"] if w else 0,
                     "totale": len(w["blocchi"]) if w else 0}
        return {"da_confermare": da, "confermati": ok, "ricerca": stato,
                "ultimo_esito": self.store.get_meta("m3.esito:" + attore, scope=self.scope)}

    def _scaduto(self, m) -> bool:
        return m.expires_at is not None and m.expires_at <= self.ora()

    def impegni(self, attore: str) -> list[dict]:
        """Gli impegni confermati di ieri, oggi e domani, in ordine. Li sceglie la data, non le parole di chi scrive."""
        oggi = _dt.datetime.fromtimestamp(self.ora()).date()
        out = [dict(m.flags["impegno"], id=m.id) for m, _ in self._mie(attore)
               if m.status == "active" and not m.requires_verification and m.flags.get("impegno") and not self._scaduto(m)]
        return sorted((i for i in out if abs((_dt.date.fromisoformat(i["giorno"]) - oggi).days) <= 1),
                      key=lambda i: (i["giorno"], i["ora"]))

    def turni_superati(self, attore: str) -> set[str]:
        """Messaggi da cui veniva un ricordo poi corretto o rifiutato: restano in archivio, ma Euri non
        deve ripescarli al posto della correzione. Con la risposta di Euri, che di solito li ripete: le due
        meta' di uno scambio hanno lo stesso riferimento, con ``:u`` e ``:a`` in fondo."""
        refs = {e.source_id.split(":", 1)[1] for m, _ in self._mie(attore) if m.status in ("superseded", "quarantined")
                for e in m.evidence if e.kind == "turn"}
        return refs | {r[:-1] + "a" for r in refs if r.endswith(":u")}

    # ------------------------------------------------------------- ricerca
    def _gia_letti(self, attore: str, tutti) -> tuple[float, set[str]]:
        """Fin dove si e' letto. L'ora da sola non basta: un messaggio puo' entrare in archivio dopo, con
        l'ora in cui e' stato scritto. Per gli ultimi giorni si ricorda quali, non solo fino a quando."""
        fino = float(self.store.get_meta("m3.fino_a:" + attore, scope=self.scope) or 0)
        letti = self.store.get_meta("m3.letti:" + attore, scope=self.scope)
        if letti is None:                        # prima volta con l'elenco: vale la sola ora
            return fino, {t.ref for t in tutti if t.observed_at <= fino}
        return fino, set(json.loads(letti))

    def _segna_letti(self, attore: str, blocco, quando: dict) -> None:
        fino, letti = self._gia_letti(attore, quando.values())
        fino = max([fino] + [t.observed_at for t in blocco])
        letti = {r for r in letti | {t.ref for t in blocco} if r in quando and quando[r].observed_at > fino - RITARDO}
        self.store.set_meta("m3.fino_a:" + attore, repr(fino), scope=self.scope)
        self.store.set_meta("m3.letti:" + attore, json.dumps(sorted(letti)), scope=self.scope)

    def cerca(self, attore: str, nome: str) -> bool:
        """Avvia la ricerca sui messaggi nuovi. False se ce n'e' gia' una in corso."""
        self.raccogli(attore)
        tutti = self.store.recent_turns(scope=self.scope, actor=attore, limit=5000)
        fino, letti = self._gia_letti(attore, tutti)
        # su tutti, non solo sui nuovi: chi scriveva puo' essersi presentato prima dell'ultima ricerca
        altri = altri_autori(tutti, nome, self.famiglia)
        turni = [t for t in tutti
                 if t.observed_at > fino - RITARDO and t.ref not in letti and t.raw_text and t.raw_text != "[rimosso]"
                 and t.conversation_id != SESSIONE_RICORDI][:MAX_TURNI]
        blocchi = []
        for _, g in itertools.groupby(turni, key=lambda t: t.conversation_id):
            g = list(g)
            blocchi += [g[i:i + BLOCCO] for i in range(0, len(g), BLOCCO)]
        with self._lock:
            w = self._lavori.get(attore)
            if w and not w["finito"]:
                return False
            w = self._lavori[attore] = {"blocchi": blocchi, "nome": nome, "altri": altri, "proposte": [], "fatti": 0,
                                        "finito": not blocchi, "errore": None,
                                        "quando": {t.ref: t for t in tutti}}
        if blocchi:
            threading.Thread(target=self._lavora, args=(w,), daemon=True).start()
        else:
            self.store.set_meta("m3.esito:" + attore, "Nessun messaggio nuovo da leggere.", scope=self.scope)
        return True

    def _lavora(self, w):            # solo modello: qui lo store non si tocca
        try:
            for b in w["blocchi"]:
                p = self.chiedi(messaggi_per_modello(b, w["nome"], w["altri"]))
                with self._lock:
                    w["proposte"].append(p); w["fatti"] += 1
        except Exception as e:       # il giro si ferma; i blocchi gia' letti restano validi
            with self._lock:
                w["errore"] = type(e).__name__
        with self._lock:
            w["finito"] = True

    def raccogli(self, attore: str) -> None:
        with self._lock:
            w = self._lavori.get(attore)
            if not w or not w["finito"] or w.get("raccolto") or not w["blocchi"]:
                return
            w["raccolto"] = True
        self.store.expire_due(scope=self.scope)
        dati = [m.flags["impegno"] for m, _ in self._mie(attore) if m.flags.get("impegno")]
        noti = [m.content for m, _ in self._mie(attore)]       # anche rifiutati e sostituiti: non si ripropongono
        attivi = [m.content for m, _ in self._mie(attore) if m.status == "active"]
        salvati, nuovi, scartati = {}, 0, 0
        for b, proposte in zip(w["blocchi"], w["proposte"]):
            for e in controlla(proposte, b, attore=attore, nome=w["nome"], famiglia=self.famiglia,
                               altri=w["altri"]):
                if e.giorno:         # stesso giorno e stessa cosa: gia' noto, a meno che adesso ci sia un'ora diversa
                    noto = any(i["giorno"] == e.giorno and simili(e.fatto, i["testo"]) and e.ora in ("", i["ora"]) for i in dati) \
                        or e.giorno < _dt.datetime.fromtimestamp(self.ora()).date().isoformat()
                else:
                    noto = any(simili(e.fatto, n) for n in noti) or not e.corregge and any(contenuto(e.fatto, n) for n in attivi)
                if not e.accettato or noto:
                    scartati += 1; continue
                prove = [(e.turno, e.citazione), *e.altre_prove]
                testo, flags, scade = impegno(e.fatto, e.giorno, e.ora) if e.giorno else (e.fatto, {}, None)
                mid = self.store.save(MemoryRecord(
                    "", self.scope, testo, Provenance("conversation", attore, e.turno.ref), "probable", "reusable",
                    requires_verification=True, expires_at=scade, flags=flags, evidence=tuple(
                        Evidence("turn", "turn:" + t.ref, attore, q, observed_at=t.observed_at) for t, q in prove)),
                    scope=self.scope)
                if mid is None:
                    scartati += 1; continue
                nuovi += 1; salvati[e.fatto] = mid; noti.append(testo); attivi.append(testo)
                if e.giorno: dati.append(flags["impegno"])
                if e.sostituisce and e.sostituisce.fatto in salvati:
                    self.store.supersede(salvati[e.sostituisce.fatto], mid, scope=self.scope); nuovi -= 1
            self._segna_letti(attore, b, w["quando"])
        esito = "%d da confermare, %d scartati dai controlli." % (nuovi, scartati)
        ospiti: dict[str, int] = {}
        for t in (t for b, _ in zip(w["blocchi"], w["proposte"]) for t in b if t.ref in w["altri"]):
            ospiti[w["altri"][t.ref]] = ospiti.get(w["altri"][t.ref], 0) + 1
        for chi, n in ospiti.items():
            esito += " Lasciati fuori i messaggi scritti da %s (%d)." % (chi, n)
        if w["errore"]:
            esito += " Ricerca interrotta: riprova."
        self.store.set_meta("m3.esito:" + attore, esito, scope=self.scope)

    # ----------------------------------------------------------- decisioni
    def _mia(self, attore, mid):
        m = self.store.get(mid, scope=self.scope)
        if m is None or m.status != "active" or self._scaduto(m) or m.provenance.actor != attore or m.provenance.source != "conversation":
            raise LookupError("ricordo inesistente")
        return m

    def _turno(self, attore, testo) -> Turn:
        t = Turn("ric-" + uuid.uuid4().hex, self.scope, "user", attore, testo, self.ora(), True, SESSIONE_RICORDI)
        self.store.append_turn(t, scope=self.scope)
        return t

    def conferma(self, attore: str, mid: str) -> None:
        m = self._mia(attore, mid)
        if not m.requires_verification:
            return
        with self.store.insieme(scope=self.scope):
            t = self._turno(attore, "Confermo il ricordo: «%s»" % m.content)
            self.store.add_evidence(mid, Evidence("user_confirmation", "turn:" + t.ref, attore, observed_at=t.observed_at),
                                    scope=self.scope)
            if not self.store.promote(mid, scope=self.scope).promote:
                raise ValueError("conferma non accettata dall'archivio")
            i = m.flags.get("impegno")
            for v, _ in self._mie(attore) if i else ():      # la stessa cena spostata alle nove prende il posto di quella alle otto
                j = v.flags.get("impegno")
                if j and v.id != mid and v.status == "active" and not v.requires_verification and j["giorno"] == i["giorno"] and simili(j["testo"], i["testo"]):
                    self.store.supersede(v.id, mid, scope=self.scope)

    def correggi(self, attore: str, mid: str, testo: str, giorno: str = "", ora: str | None = None) -> str:
        testo = " ".join((testo or "").split())
        if not 4 <= len(testo) <= 300:
            raise ValueError("scrivi il ricordo in una frase")
        m = self._mia(attore, mid)
        flags, scade = {}, None
        if m.flags.get("impegno"):
            i = m.flags["impegno"]
            try:
                testo, flags, scade = impegno(testo, giorno or i["giorno"], i["ora"] if ora is None else ora)
            except ValueError:
                raise ValueError("data o ora non valida")
            if scade <= self.ora():
                raise ValueError("questo giorno è già passato")
        if testo == m.content:
            self.conferma(attore, mid); return mid
        with self.store.insieme(scope=self.scope):      # mai il vecchio superato senza il nuovo confermato
            t = self._turno(attore, "Correggo il ricordo «%s»: «%s»" % (m.content, testo))
            nuovo = self.store.save(MemoryRecord(
                "", self.scope, testo, Provenance("conversation", attore, t.ref), "probable", "reusable",
                requires_verification=True, expires_at=scade, flags=flags,
                evidence=(Evidence("user_confirmation", "turn:" + t.ref, attore, observed_at=t.observed_at),)), scope=self.scope)
            if nuovo is None:
                raise ValueError("questo ricordo c'è già o non si può salvare")
            if not self.store.supersede(mid, nuovo, scope=self.scope):
                raise ValueError("il ricordo da correggere non c'è più")
            if not self.store.promote(nuovo, scope=self.scope).promote:
                raise ValueError("conferma non accettata dall'archivio")
        return nuovo

    def rifiuta(self, attore: str, mid: str) -> None:
        self._mia(attore, mid)
        self.store.quarantine([mid], "rifiutato dalla persona", scope=self.scope)
