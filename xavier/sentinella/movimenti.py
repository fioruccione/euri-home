"""Il registro dei movimenti: luogo e ora, anche a sentinella spenta. Nient'altro: ne' immagini ne' persone.

Serve a sapere che cosa e' normale in casa. Conserva solo i sensori con ``"conserva": true`` in casa.json e cancella da solo cio'
che ha piu' di 90 giorni. Tiene anche i periodi di ascolto: dove manca l'ascolto, il silenzio non vuol dire che non e' successo niente.
Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
import datetime as dt, os, sqlite3

GIORNI = 90
BATTITO = 300             # ogni quanto si allunga il periodo di ascolto in corso
VICINI = 5                # secondi: lo stesso fatto arrivato da due strade

SCHEMA = """
create table if not exists movimenti(entity_id text not null, ts real not null, fonte text not null, primary key(entity_id, ts)) without rowid;
create table if not exists ascolto(da real primary key, a real not null) without rowid;
"""


class Registro:
    def __init__(self, file, sensori):
        self.file = file; self.nomi = {s["id"]: s["nome"] for s in sensori}
        self.ids = {s["id"]: s["come"] for s in sensori if s.get("conserva") and s["come"] != "attributo"}
        os.close(os.open(file, os.O_CREAT | os.O_WRONLY, 0o600))
        self.db = sqlite3.connect(file, check_same_thread=False, timeout=5, isolation_level=None)
        self.db.executescript(SCHEMA)
        self.da = None; self.segnato = self.pulito = 0.0

    def aggiungi(self, ident, quando, fonte="diretta"):
        if self.db.execute("select 1 from movimenti where entity_id=? and ts between ? and ?", (ident, quando - VICINI, quando + VICINI)).fetchone():
            return False
        self.db.execute("insert into movimenti values(?,?,?)", (ident, quando, fonte))
        return True

    def pulse(self, ident, valore, prima, quando, adesso):
        """``prima`` = ultimo valore buono; ``quando`` = l'ora scritta nel valore, per le telecamere."""
        come = self.ids.get(ident)
        if come == "orario" and quando is not None and quando > adesso - GIORNI * 86400:
            self.aggiungi(ident, quando)                   # porta la sua ora: dopo un riavvio si recupera senza doppioni
        elif come == "acceso" and valore == "on" and prima not in (None, "on"):
            self.aggiungi(ident, adesso)                   # se non si sa com'era prima, non si sa quando si e' aperto

    def collegamento(self, c_e, adesso):
        if c_e and self.da is None:
            self.da = self.segnato = adesso
            self.db.execute("insert or replace into ascolto values(?,?)", (adesso, adesso))
        elif not c_e and self.da is not None:
            self._allunga(adesso); self.da = None

    def _allunga(self, adesso):
        self.db.execute("update ascolto set a=? where da=?", (adesso, self.da)); self.segnato = adesso

    def tempo(self, adesso):
        if self.da is not None and adesso - self.segnato >= BATTITO: self._allunga(adesso)
        if adesso - self.pulito >= 86400:
            limite = adesso - GIORNI * 86400; self.pulito = adesso
            self.db.execute("delete from movimenti where ts<?", (limite,)); self.db.execute("delete from ascolto where a<?", (limite,))


def elenco(reg, tz, adesso, giorni):
    """Per la pagina: giorno per giorno, luogo e orari. ``None`` = di quel posto non si sapeva ancora niente; ``scoperti`` = minuti senza ascolto."""
    db = sqlite3.connect("file:%s?mode=ro" % reg.file, uri=True, timeout=5)
    try:
        righe = db.execute("select entity_id, ts from movimenti order by ts").fetchall(); ascolto = db.execute("select da, a from ascolto order by da").fetchall()
    finally:
        db.close()
    per, primo = {}, {}
    for i, ts in righe:
        if i not in reg.ids: continue
        x = dt.datetime.fromtimestamp(ts, tz); primo.setdefault(i, x.date()); per.setdefault(x.date(), {}).setdefault(i, []).append(x.strftime("%H:%M"))
    oggi = dt.datetime.fromtimestamp(adesso, tz).date(); inizio = min(primo.values(), default=oggi); diretta = ascolto[0][0] if ascolto else adesso
    fuori = []
    for k in range(giorni):
        g = oggi - dt.timedelta(days=k)
        if g < inizio: break
        da = dt.datetime.combine(g, dt.time(), tz).timestamp(); a = min(adesso, dt.datetime.combine(g + dt.timedelta(days=1), dt.time(), tz).timestamp())
        coperti = sum(max(0, min(a, y) - max(da, diretta, x)) for x, y in ascolto)
        fuori.append({"giorno": g.isoformat(), "voci": [{"nome": reg.nomi[i], "ore": per.get(g, {}).get(i, []) if i in primo and g >= primo[i] else None} for i in reg.ids],
                      "recuperato": da < diretta, "scoperti": max(0, round((a - max(da, diretta) - coperti) / 60)) if a > diretta else 0})
    return {"giorni": fuori, "altri": inizio < oggi - dt.timedelta(days=giorni - 1), "conservati": GIORNI}
