import json, os, sqlite3, stat, threading, urllib.error, urllib.request

import sentinella as m
from guardia import Guardia
from movimenti import Registro, elenco
from recupera_movimenti import recupera
from test_guardia import ANTI, FIN, GAR, GIA, SENSORI, T, img

CONSERVA = [dict(s, conserva=s["id"] in (GIA, FIN)) for s in SENSORI]


def righe(f, q="select entity_id, ts, fonte from movimenti order by ts"): return sqlite3.connect(f).execute(q).fetchall()


def nuova(tmp_path, b):
    f = str(tmp_path / "mov.db")
    return f, m.Sentinella(CONSERVA, lambda *a: True, file=str(tmp_path / "stato"), orologio=lambda: b["t"], registro=Registro(f, CONSERVA))


def test_registra_anche_da_spenta_e_solo_i_sensori_scelti(tmp_path):
    b = {"t": T(21)}; f, s = nuova(tmp_path, b); assert not s.vista()["attiva"] and stat.S_IMODE(os.stat(f).st_mode) == 0o600
    m.applica(s, {"a": {GIA: {"s": img(T(20)), "a": {}}, GAR: {"s": img(T(20)), "a": {}}, FIN: {"s": "off", "a": {}}, ANTI: {"s": "on", "a": {}}}}); s.collegamento(True)
    b["t"] += 60; m.applica(s, {"c": {FIN: {"+": {"s": "on"}}, GAR: {"+": {"s": img(T(21))}}}}); b["t"] += 60; m.applica(s, {"c": {FIN: {"+": {"s": "off"}}}})
    assert [(i, t) for i, t, _ in righe(f)] == [(GIA, T(20)), (FIN, T(21) + 60)]
    # riavvio: il valore di prima torna uguale e non si conta due volte; un finestrone gia' aperto non ha un'ora nota
    f, s = nuova(tmp_path, b); m.applica(s, {"a": {GIA: {"s": img(T(20)), "a": {}}, FIN: {"s": "on", "a": {}}}}); assert len(righe(f)) == 2


def test_ascolto_con_i_buchi_e_pulizia(tmp_path):
    b = {"t": T(21)}; f, s = nuova(tmp_path, b); s.collegamento(True)
    for _ in range(3): b["t"] += 300; s.giro()
    s.collegamento(False); fine = b["t"]; b["t"] += 1000; s.giro(); s.collegamento(True); b["t"] += 400; s.giro()
    assert righe(f, "select da, a from ascolto") == [(T(21), fine), (fine + 1000, fine + 1400)]
    m.applica(s, {"a": {GIA: {"s": img(T(20)), "a": {}}}}); b["t"] += 91 * 86400; s.giro(); assert righe(f) == [] and len(righe(f, "select * from ascolto")) == 1


def test_registro_guasto_non_ferma_gli_avvisi(tmp_path):
    b = {"t": T(21)}; f, s = nuova(tmp_path, b); m.applica(s, {"a": {FIN: {"s": "off", "a": {}}}}); s.collegamento(True); s.accendi("ada", T(23)); s.registro.db.close()
    m.applica(s, {"c": {FIN: {"+": {"s": "on"}}}}); assert any("Finestrone" in x["testo"] for x in s.coda) and s.giro()


def test_recupero_dalla_storia(tmp_path):
    f = str(tmp_path / "r.db"); r = Registro(f, CONSERVA); g = Guardia(CONSERVA)
    h = lambda i, *v: [dict({"state": x, "last_changed": c}, **({"entity_id": i} if k == 0 else {})) for k, (x, c) in enumerate(v)]
    st = [h(GIA, ("unknown", "2027-01-01T08:00:00+00:00"), (img(T(10)), "2027-01-01T09:00:20+00:00"), (img(T(11)), "2027-01-01T10:00:20+00:00")), h(GAR, (img(T(9)), "2027-01-01T08:00:20+00:00")),
          h(FIN, ("off", "2027-01-01T08:00:00+00:00"), ("unavailable", "2027-01-01T08:10:00+00:00"), ("on", "2027-01-01T16:30:00+00:00"), ("off", "2027-01-01T16:30:13+00:00")), []]
    assert recupera(r, g, st, T(20)) == {GIA: 2, FIN: 1} and recupera(r, g, st, T(20)) == {} and {x[2] for x in righe(f)} == {"storia"}


def test_elenco_per_la_pagina(tmp_path):
    """Un vuoto non e' mai spacciato per "niente": o non c'era ancora il sensore, o mancava l'ascolto."""
    b = {"t": T(21)}; f, s = nuova(tmp_path, b); r = s.registro; G = 86400
    r.aggiungi(GIA, T(10) - 2 * G, "storia"); r.aggiungi(GIA, T(9) - 2 * G, "storia"); r.aggiungi(FIN, T(8), "storia"); s.collegamento(True); b["t"] += 3600; s.collegamento(False); b["t"] += 1800
    e = elenco(r, s.g.tz, b["t"], 7); o = [{v["nome"]: v["ore"] for v in g["voci"]} for g in e["giorni"]]; n = {x["id"]: x["nome"] for x in CONSERVA}
    assert [g["giorno"] for g in e["giorni"]] == ["2027-01-01", "2026-12-31", "2026-12-30"] and not e["altri"] and elenco(r, s.g.tz, b["t"], 2)["altri"]
    assert o[0] == {n[GIA]: [], n[FIN]: ["08:00"]} and o[1] == {n[GIA]: [], n[FIN]: None} and o[2][n[GIA]] == ["09:00", "10:00"]
    assert [(g["recuperato"], g["scoperti"]) for g in e["giorni"]] == [(True, 30), (True, 0), (True, 0)]
    b["t"] += G; assert elenco(r, s.g.tz, b["t"], 1)["giorni"][0]["recuperato"] is False


def test_porta_dei_movimenti(tmp_path):
    b = {"t": T(21)}; f, s = nuova(tmp_path, b); s.collegamento(True); b["t"] += 200; h = m.servi(s, 0); threading.Thread(target=h.serve_forever, daemon=True).start()
    def c(v):
        try: return 200, json.load(urllib.request.urlopen("http://127.0.0.1:%d%s" % (h.server_port, v), timeout=5))
        except urllib.error.HTTPError as e: return e.code, None
    codice, v = c("/movimenti?giorni=7"); assert codice == 200 and v["giorni"][0]["scoperti"] == 0
    assert [c(x)[0] for x in ("/movimenti", "/movimenti?giorni=0", "/movimenti?giorni=91", "/movimenti?giorni=7;x")] == [404] * 4
    s.registro.file = str(tmp_path / "manca"); assert c("/movimenti?giorni=7")[0] == 503
    s.registro = None; assert c("/movimenti?giorni=7")[0] == 404; h.shutdown()
