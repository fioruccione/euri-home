"""La sentinella, parte che decide: quali cambiamenti dei sensori contano, che cosa dire e quando spegnersi.

Nessuna rete e nessun modello: riceve valori e orari, restituisce avvisi. Parla della casa, mai delle persone.
Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
import datetime as dt
from zoneinfo import ZoneInfo

GRUPPO = 15 * 60          # dopo il primo avviso di un posto, gli altri movimenti finiscono in un solo riepilogo
FITTI = 4                 # dopo tanti avvisi dallo stesso posto si raggruppa per un'ora: piu' di rado, mai in silenzio
GRUPPO_LUNGO = 60 * 60    # il conto e' per posto: un giardino agitato non deve far tacere il garage
MASSIMO_ORE = 12
CIECA = 120               # secondi senza collegamento prima di contarli come scoperti
ASSENTI = ("unavailable", "unknown", "", None)


class Errore(ValueError):
    pass


class Guardia:
    """``sensori``: [{id, nome, come: "orario"|"acceso"|"attributo", modo: "subito"|"raggruppa"|"registro"}]."""

    def __init__(self, sensori, zona="Europe/Rome", stato=None):
        self.sensori = {s["id"]: s for s in sensori}
        self.tz = ZoneInfo(zona)
        self.visti = {}            # ultimo valore buono: serve anche da spenta, per non scambiare il vecchio per nuovo
        self.assenti = {}          # sensore -> da quando non risponde
        self.cieca_da = None
        self.turno = stato or None

    # ---------------------------------------------------------------- orari
    def ora(self, t):
        return dt.datetime.fromtimestamp(t, self.tz).strftime("%-H:%M")

    def _quando(self, valore, adesso):
        """L'ora scritta nel valore (le telecamere la danno senza fuso: e' quella di casa)."""
        try:
            d = dt.datetime.fromisoformat(str(valore).replace("Z", "+00:00"))
        except ValueError:
            return None
        t = (d if d.tzinfo else d.replace(tzinfo=self.tz)).timestamp()
        return t if t <= adesso + 60 else None

    # ---------------------------------------------------------------- accendere e spegnere
    @property
    def attiva(self):
        return self.turno is not None

    def accendi(self, chi, fino, adesso):
        if not adesso + 60 <= fino <= adesso + MASSIMO_ORE * 3600:
            raise Errore("la sentinella può restare accesa al massimo %d ore" % MASSIMO_ORE)
        if self.cieca_da is not None:
            raise Errore("in questo momento non ricevo i sensori: riprova tra poco")
        self.turno = {"chi": chi, "da": adesso, "fino": fino, "vivo": adesso, "scatti": {}, "gruppi": {}, "avvisi": {}, "scoperta": 0, "muti": {}}
        nota = []
        for i, s in self.sensori.items():
            if s["modo"] == "registro":
                continue
            if i in self.assenti or i not in self.visti:
                nota.append("%s non risponde" % s["nome"])
            elif s["come"] == "acceso" and self.visti[i] == "on":
                nota.append("%s risulta già aperto" % s["nome"])
        self.turno["nota"] = nota
        return ["Sentinella accesa fino alle %s.%s" % (self.ora(fino), " Attenzione: %s." % "; ".join(nota) if nota else "")]

    def spegni(self, adesso, motivo="spenta"):
        if not self.turno:
            return []
        fuori = self._chiudi_gruppi(adesso, tutti=True, zitto=True)
        t = self.turno; fine = min(adesso, t["fino"])
        if self.cieca_da is not None:
            t["scoperta"] += max(0, adesso - self.cieca_da); self.cieca_da = adesso
        righe = []
        for i, s in self.sensori.items():
            oo = [self.ora(x) for x in t["scatti"].get(i, ())]
            if oo:
                righe.append("%s: %s (%s%s)" % (s["nome"], "1 volta" if len(oo) == 1 else "%d volte" % len(oo), "ultime: " if len(oo) > 6 else "", ", ".join(oo[-6:])))
        muti = dict(t["muti"])
        for i, da in self.assenti.items():
            if i in self.sensori: muti[i] = muti.get(i, 0) + adesso - max(da, t["da"])
        buchi = ["%s muto per %d minuti" % (self.sensori[i]["nome"], round(x / 60)) for i, x in muti.items() if x >= 300 and self.sensori[i]["modo"] != "registro"]
        if t["scoperta"] >= CIECA:
            buchi.insert(0, "per %d minuti non ho ricevuto nessun sensore" % round(t["scoperta"] / 60))
        testo = "Sentinella %s alle %s. " % (motivo, self.ora(fine))
        testo += ("; ".join(righe) + "." if righe else "Nessuno scatto dai sensori" + (" che rispondevano." if buchi else ".")) + (" Attenzione: %s." % "; ".join(buchi) if buchi else "")
        self.turno = None
        return fuori + [testo]

    # ---------------------------------------------------------------- pulse
    def pulse(self, ident, valore, adesso, attributi=None):
        """Un valore arrivato da Home Assistant. Restituisce gli avvisi da mandare."""
        s = self.sensori.get(ident)
        if s is None:
            return []
        if s["come"] == "attributo":
            if s["attributo"] not in (attributi or {}):
                return []
            valore = attributi[s["attributo"]]
        if valore in ASSENTI:
            if s["come"] != "attributo":
                self.assenti.setdefault(ident, adesso)
            return []
        da = self.assenti.pop(ident, None)
        if da is not None and self.turno:
            self.turno["muti"][ident] = self.turno["muti"].get(ident, 0) + adesso - max(da, self.turno["da"])
        prima, self.visti[ident] = self.visti.get(ident), valore
        if valore == prima or prima is None and s["come"] == "acceso" and not (valore == "on" and self.turno and self.turno.get("ripresa")):
            return []                                    # ripetizione, oppure il primo valore dopo l'avvio: e' la situazione di partenza
        if s["come"] == "acceso":
            if valore != "on":
                return []
            quando = adesso
        else:
            quando = self._quando(valore, adesso)
            if quando is None or (self._quando(prima, adesso) or 0) >= quando:
                return []
        # il valore porta la sua ora: conta anche se e' il primo di quella telecamera, ma mai due volte (dopo un riavvio torna uguale)
        if not self.turno or quando < self.turno["da"] - 1 or s["come"] != "acceso" and quando <= max(self.turno["scatti"].get(ident) or [0]):
            return []
        t = self.turno; t["scatti"].setdefault(ident, []).append(quando)
        if s["modo"] == "registro":
            return []
        if s["modo"] == "subito":
            return ["%s alle %s." % (s["frase"], self.ora(quando))]
        g = t["gruppi"].get(ident)
        if g:
            g["altri"] += 1; g["ultimo"] = quando
            return []
        t["gruppi"][ident] = {"dal": adesso, "altri": 0, "ultimo": quando}
        return self._avviso(ident, "%s alle %s." % (s["frase"], self.ora(quando)))

    def _avviso(self, ident, testo):
        n = self.turno["avvisi"][ident] = self.turno["avvisi"].get(ident, 0) + 1
        return [testo + (" Da qui in poi di questo posto ti scrivo più di rado." if n == FITTI else "")]

    def _chiudi_gruppi(self, adesso, tutti=False, zitto=False):
        fuori = []
        for i, g in list(self.turno["gruppi"].items()):
            if tutti or adesso - g["dal"] >= (GRUPPO if self.turno["avvisi"].get(i, 0) < FITTI else GRUPPO_LUNGO):
                del self.turno["gruppi"][i]
                if g["altri"] and not zitto:
                    fuori += self._avviso(i, "%s ancora %s, l'ultima alle %s." % (
                        self.sensori[i]["frase"], "1 volta" if g["altri"] == 1 else "%d volte" % g["altri"], self.ora(g["ultimo"])))
        return fuori

    # ---------------------------------------------------------------- tempo che passa
    def collegamento(self, c_e, adesso):
        """Il collegamento con Home Assistant si e' interrotto o e' tornato."""
        if not c_e:
            self.cieca_da = self.cieca_da if self.cieca_da is not None else adesso
            return []
        da, self.cieca_da = self.cieca_da, None
        if self.turno and da is not None and adesso - max(da, self.turno["da"]) >= CIECA:
            buco = adesso - max(da, self.turno["da"]); self.turno["scoperta"] += buco
            return ["Sono tornata: dalle %s alle %s non ricevevo i sensori." % (self.ora(adesso - buco), self.ora(adesso))]
        return []

    def riprendi(self, adesso):
        """Dopo un riavvio: il tempo in cui il servizio era fermo e' scoperto."""
        if self.turno:
            self.cieca_da = self.turno["vivo"]; self.turno["ripresa"] = True

    def tempo(self, adesso):
        """Da chiamare spesso: chiude i gruppi e spegne alla scadenza."""
        if not self.turno:
            return []
        self.turno["vivo"] = adesso
        if adesso >= self.turno["fino"]:
            return self.spegni(adesso, "finita")
        return self._chiudi_gruppi(adesso)

    def vista(self):
        """Per la pagina e per Euri: niente che riguardi le persone, a parte chi l'ha accesa."""
        t = self.turno
        nomi = [s["nome"] for s in self.sensori.values() if s["modo"] != "registro"]
        if not t:
            return {"attiva": False, "collegata": self.cieca_da is None, "sensori": nomi}
        return {"attiva": True, "chi": t["chi"], "da": t["da"], "fino": t["fino"], "fino_ora": self.ora(t["fino"]), "collegata": self.cieca_da is None, "sensori": nomi, "nota": t["nota"],
                "scatti": [{"nome": self.sensori[i]["nome"], "ore": [self.ora(x) for x in v]} for i, v in t["scatti"].items() if i in self.sensori]}
