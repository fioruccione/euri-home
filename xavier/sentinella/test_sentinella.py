import json, threading, time, urllib.error, urllib.request

import pytest

import sentinella as m
from test_guardia import GIA, FIN, ANTI, SENSORI, T, img


@pytest.fixture
def banco(tmp_path):
    b = type("B", (), {})(); b.t = T(21); b.su = True; b.fuori = []
    def spedisci(coda, d):
        if b.su: b.fuori.append((coda, d))
        return b.su
    b.nuova = lambda: m.Sentinella(SENSORI, spedisci, file=str(tmp_path / "stato.json"), orologio=lambda: b.t)
    b.testi = lambda: [d["testo"] for c, d in b.fuori if c == ""]; b.battiti = lambda: [d["attiva"] for c, d in b.fuori if c]
    b.s = b.nuova(); m.applica(b.s, {"a": {GIA: {"s": img(T(15)), "a": {}}, FIN: {"s": "off", "a": {}}, ANTI: {"s": "on", "a": {"last_triggered": "2026-12-30T20:00:00+00:00"}}}}); b.s.collegamento(True)
    return b


def test_avvisi_in_ordine_e_niente_perso(banco):
    b = banco; b.s.accendi("ada", T(23)); b.su = False; assert b.s.giro() is False and b.fuori == []
    b.t += 30; m.applica(b.s, {"c": {GIA: {"+": {"s": img(b.t - 20)}}}}); m.applica(b.s, {"c": {ANTI: {"+": {"a": {"last_triggered": "2027-01-01T20:00:20+00:00"}}}, GIA: {"+": {"a": {"x": 1}}}}})
    b.su = True; assert b.s.giro() and "accesa fino" in b.testi()[0]
    assert len(b.testi()) == 3 and "giardino alle 21:00" in b.testi()[1] and "Anti-distacco" in b.testi()[2]


def test_battito(banco):
    b = banco; b.s.giro(); assert b.battiti() == [False]; b.s.accendi("ada", T(23)); b.s.giro(); b.t += 60; b.s.giro(); assert b.battiti() == [False, True]
    b.t += 300; b.s.giro(); assert b.battiti()[-2:] == [True, True]; b.s.collegamento(False); b.t += 400; b.s.giro(); assert len(b.battiti()) == 3      # cieca: tace, e ci pensa Home Assistant
    b.s.spegni(); b.s.giro(); b.s.giro(); assert b.battiti()[3:] == [False]


def test_riavvio_riprende(banco):
    b = banco; b.s.accendi("ada", T(23)); b.s.giro(); b.t += 1800; n = b.nuova(); assert n.vista()["attiva"] and not n.vista()["collegata"]
    n.collegamento(True); n.giro(); assert "Sono tornata: dalle 21:00 alle 21:30" in b.testi()[-1]; n.spegni(); assert not b.nuova().vista()["attiva"]


def test_porta_locale(banco):
    h = m.servi(banco.s, 0); threading.Thread(target=h.serve_forever, daemon=True).start()
    def c(v, d=None):
        try: r = urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:%d%s" % (h.server_port, v), d and json.dumps(d).encode()), timeout=5); return r.status, json.load(r)
        except urllib.error.HTTPError as e: return e.code, json.load(e)
    assert h.server_address[0] == "127.0.0.1" and c("/stato")[1]["attiva"] is False and c("/accendi", {"chi": "ada", "fino": T(20)})[0] == 400 and c("/accendi", {"x": 1})[0] == 400
    assert c("/accendi", {"chi": "ada", "fino": T(23)})[1]["fino_ora"] == "23:00" and c("/spegni", {"x": 1})[1]["attiva"] is False and c("/altro")[0] == 404; h.shutdown()


def test_ascolto_vero_con_caduta(tmp_path):
    """Un Home Assistant finto: manda la situazione, un movimento, poi cade e ritorna."""
    ws = pytest.importorskip("websockets.sync.server"); giri = []
    def casa(w):
        w.send('{"type":"auth_required"}'); assert json.loads(w.recv())["access_token"] == "finto"; w.send('{"type":"auth_ok"}'); r = json.loads(w.recv()); giri.append(r)
        w.send(json.dumps({"id": 1, "type": "result", "success": True})); w.send(json.dumps({"id": 1, "type": "event", "event": {"a": {GIA: {"s": "2027-01-01T10:00:00", "a": {}}, FIN: {"s": "off", "a": {}}}}}))
        if len(giri) == 1: time.sleep(.2); w.send(json.dumps({"id": 1, "type": "event", "event": {"c": {FIN: {"+": {"s": "on"}}}}})); time.sleep(.2); return
        time.sleep(1)
    with ws.serve(casa, "127.0.0.1", 0) as srv:
        threading.Thread(target=srv.serve_forever, daemon=True).start(); s = m.Sentinella(SENSORI, lambda *a: True, file=str(tmp_path / "s")); f = threading.Event(); visti = []
        vero = s.collegamento; s.collegamento = lambda x: (visti.append(x), vero(x), x and not s.g.attiva and s.accendi("ada", time.time() + 3600))
        t = threading.Thread(target=m.ascolta, args=(s, "http://127.0.0.1:%d" % srv.socket.getsockname()[1], lambda: "finto", f), daemon=True); t.start()
        for _ in range(100):
            if visti == [True, False, True]: break
            time.sleep(.05)
        f.set(); srv.shutdown()
    assert visti[:3] == [True, False, True] and giri[0]["type"] == "subscribe_entities" and set(giri[0]["entity_ids"]) == {x["id"] for x in SENSORI} and any("Finestrone aperto" in x["testo"] for x in s.coda)


def test_le_automazioni_parlano_solo_al_telefono():
    import os
    for n in ("avviso", "battito"):
        with open(os.path.join(m.QUI, "automazione_%s.json" % n), encoding="utf-8") as f: a = json.load(f)
        assert {x["action"] for x in a["actions"] if "action" in x} == {"notify.@TELEFONO@"} and a["triggers"][0]["local_only"]
