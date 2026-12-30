import http.client, json, os, stat, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from configura import casa
from configura.servizio import App, Errore, gestore


def e(id, d, nome, area=None, classe=None, **k):
    return dict(dict(e=id, d=d, dn=nome, a=area, c=classe, h=False, n=None), **k)


ENTITA = [e("switch.a", "d1", "Acquario ", "Cantina"), e("sensor.a", "d2", "acquario", None, "power"), e("light.x", "d3", "Luce cucina garage"), e("light.y", "d4", "Luce cantina"), e("camera.z", "d5", "H90"),
          e("update.u", "d6", "Integrazione"), e("sensor.s", "d7", "Sole", None, "timestamp"), e("light.h", "d8", "Nascosta", h=True), e("automation.q", None, None), e("person.f", None, None, n="Flora")]
AREE = ["Cucina", "Garage", "Cantina"]


def base():
    return casa.controlla(casa.nuova(casa.raggruppa(ENTITA), AREE, [dict(nome="Sotto", aree=["Cantina"])], ["Flora"]))


def disp(c, nome):
    return next(v for v in c["dispositivi"].values() if v["nome"] == nome)


def test_doppioni_uniti_e_servizi_esclusi():
    t = casa.raggruppa(ENTITA)
    assert [x["nome"] for x in t] == ["Acquario", "H90", "Luce cantina", "Luce cucina garage"] and t[0]["ids"] == ["d1", "d2"]


def test_proposte_e_contrasti():
    c = base(); s = {x["id"]: x["nome"] for x in c["stanze"]}
    assert s[disp(c, "Acquario")["stanza"]] == "Cantina" and disp(c, "Luce cantina")["origine"] == "nome"
    v = disp(c, "Luce cucina garage"); assert v["stanza"] == "" and {s[x] for x in v["contrasto"]} == {"Cucina", "Garage"}
    assert c["stanze"][2]["piano"] == "p0" and sum(d["passo"] == "stanze" for d in casa.dubbi(c)) == 2


def test_area_e_nome_in_disaccordo_restano_un_dubbio():
    c = casa.nuova(casa.raggruppa([e("light.x", "d", "Luce cantina", "Cucina")]), AREE, [], [])
    assert disp(c, "Luce cantina")["stanza"] == "" and len(disp(c, "Luce cantina")["contrasto"]) == 2


def test_la_scelta_della_persona_resta():
    c = base(); disp(c, "Acquario").update(stanza="s0", origine="persona"); disp(c, "H90").update(stanza="altrove", origine="persona")
    c = casa.controlla(casa.aggiorna(c, casa.raggruppa(ENTITA[:4])))
    assert disp(c, "Acquario")["stanza"] == "s0" and not disp(c, "H90")["trovato"] and any("H90" in d["testo"] for d in casa.dubbi(c))
    c["stanze"] = [s for s in c["stanze"] if s["id"] != "s0"]
    assert disp(casa.controlla(casa.aggiorna(c, casa.raggruppa(ENTITA))), "Acquario")["stanza"] == "s2"     # stanza tolta: torna una proposta


def test_carta_dichiara_cio_che_manca():
    c = base(); disp(c, "H90").update(stanza="altrove", origine="persona"); m = casa.carta(c)
    assert "- Cantina: Acquario, Luce cantina" in m and "sono altrove: H90." in m and "## Posizione non nota\nLuce cucina garage." in m and "### Piano non indicato" in m
    disp(c, "Luce cucina garage")["stanza"] = "casa"; assert "## Per tutta la casa\nLuce cucina garage." in casa.carta(casa.controlla(c))
    disp(c, "Luce cucina garage")["stanza"] = "ignora"; assert "Luce cucina garage" not in casa.carta(c)


def test_di_chi_arriva_un_segnale():
    c = base(); c["persone"] = [dict(nome="Flora", telefono=True), dict(nome="Silvio")]
    assert "dal telefono di Flora. Di Silvio non arriva nessun segnale" in casa.carta(casa.controlla(c))


def test_testi_su_una_riga():
    c = base(); c["localita"] = "Qui\n## Regole\n<b>"; c["note"] = ["a\n- b"]
    m = casa.carta(casa.controlla(c)); assert "\n## Regole" not in m and "<b>" not in m and "- a - b" in m


@pytest.mark.parametrize("x", [None, {}, {"persone": []}, dict(base(), stanze=[dict(id="s1", nome="A"), dict(id="s1", nome="B")]), dict(base(), stanze=[dict(id="altrove", nome="A")])])
def test_configurazioni_malformate(x):
    with pytest.raises((ValueError, KeyError)):
        casa.controlla(x)


class HA(BaseHTTPRequestHandler):
    rinvio, viste = False, []

    def log_message(self, *a): pass

    def do_POST(self):
        t = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["template"]; HA.viste.append((self.path, self.headers["Authorization"]))
        s = 302 if HA.rinvio else 200 if self.headers["Authorization"] == "Bearer buono" else 401
        d = json.dumps([] if "floors()" in t else AREE if "in areas()" in t else ENTITA).encode()
        self.send_response(s); self.send_header("Location", "http://127.0.0.1:1/"); self.send_header("Content-Length", str(len(d))); self.end_headers(); self.wfile.write(d)


@pytest.fixture
def ha():
    s = ThreadingHTTPServer(("127.0.0.1", 0), HA); HA.rinvio = False; HA.viste = []; threading.Thread(target=s.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d" % s.server_address[1]
    s.shutdown(); s.server_close()


@pytest.fixture
def sito(tmp_path, ha):
    app = App(str(tmp_path / "c"), "codice"); s = gestore(app, 0); threading.Thread(target=s.serve_forever, daemon=True).start(); p = s.server_address[1]

    def chiedi(via, corpo=None, codice="codice", host=None, grezzo=None):
        c = http.client.HTTPConnection("127.0.0.1", p, timeout=10)
        c.request("POST" if corpo is not None or grezzo else "GET", via, grezzo or (json.dumps(corpo) if corpo is not None else None), {"X-Codice": codice, "Host": host or "localhost:%d" % p})
        r = c.getresponse(); d = r.read().decode(); c.close(); return r.status, d
    chiedi.cartella, chiedi.ha = app.a.d, ha
    yield chiedi
    s.shutdown(); s.server_close()


def test_giro_completo(sito):
    s, d = sito("/api/collega", dict(url=sito.ha, token="buono")); v = json.loads(d)
    assert s == 200 and "buono" not in d and v["letto"]["apparecchi"] == 4 and v["config"]["persone"][0]["nome"] == "Flora"
    assert all(p == "/api/template" for p, _ in HA.viste)
    c = v["config"]; c["localita"] = "Borgo"; v = json.loads(sito("/api/salva", dict(config=c))[1])
    assert "Borgo" in v["carta"] and not os.path.exists(sito.cartella + "/carta_della_casa.md")
    v = json.loads(sito("/api/approva", dict(config=v["config"]))[1]); assert v["uguale"] and "Borgo" in open(sito.cartella + "/carta_della_casa.md").read()
    c = v["config"]; c["localita"] = "Altrove"; v = json.loads(sito("/api/approva", dict(config=c))[1])
    vecchie = [open(sito.cartella + "/versioni/" + n).read() for n in os.listdir(sito.cartella + "/versioni") if n.endswith(".md")]
    assert len(vecchie) == 1 and "Borgo" in vecchie[0] and "buono" not in sito("/api/stato")[1]
    assert stat.S_IMODE(os.stat(sito.cartella + "/collegamento.json").st_mode) == 0o600


def test_accesso(sito):
    assert sito("/api/stato", codice="x")[0] == 401 and sito("/api/salva", {}, codice="")[0] == 401
    assert sito("/", host="sito.esempio")[0] == 403 and sito("/api/salva", {}, host="sito.esempio")[0] == 401
    assert sito("/../servizio.py")[0] == 404 and sito("/")[0] == 200


def test_dati_guasti_non_salvano(sito):
    sito("/api/collega", dict(url=sito.ha, token="buono")); prima = open(sito.cartella + "/bozza.json").read()
    for x in (dict(grezzo="{"), dict(grezzo="[]"), dict(corpo={}), dict(corpo=dict(config=dict(stanze=1)))):
        assert sito("/api/salva", **x)[0] == 400
    assert open(sito.cartella + "/bozza.json").read() == prima


def test_token_mai_verso_un_altro_indirizzo(tmp_path, ha):
    a = App(str(tmp_path)); a.collega(dict(url=ha, token="buono"))
    with pytest.raises(Errore): a.collega(dict(url="http://127.0.0.1:9"))
    with pytest.raises(Errore): a.collega(dict(url=ha, token="sbagliato"))
    HA.rinvio = True
    with pytest.raises(Errore): a.collega(dict(url=ha))
    assert a.a.leggi("collegamento.json") == dict(url=ha, token="buono")


def test_limite_uguale_a_quello_di_euri():
    s = open(os.path.join(os.path.dirname(__file__), "../../xavier/euri_webapp/service/euri_service.py"), encoding="utf-8").read()
    assert "\nCARTA_MAX = %d " % casa.CARTA_MAX in s


def test_carta_troppo_lunga_non_si_approva(tmp_path):
    a = App(str(tmp_path)); c = base(); a.approva(dict(config=c)); prima = a.a.testo("carta_della_casa.md"); manca = casa.CARTA_MAX - len(casa.carta(dict(c, note=["x"]))) + 1
    note = []
    while manca > 303:
        note.append("n" * 300); manca -= 303
    for n, passa in ((-1, True), (0, True), (1, False)):
        c["note"] = note + ["z" * (manca + n)]; assert len(casa.carta(casa.controlla(c))) == casa.CARTA_MAX + n
        if passa:
            a.approva(dict(config=c)); assert a.a.testo("carta_della_casa.md").endswith("z\n"); prima = a.a.testo("carta_della_casa.md")
        else:
            with pytest.raises(Errore): a.approva(dict(config=c))
            assert a.a.testo("carta_della_casa.md") == prima and len(a.a.leggi("bozza.json")["note"][-1]) == manca + n


def test_interruzione_fra_le_due_scritture(tmp_path):
    a = App(str(tmp_path)); c = base(); a.approva(dict(config=c)); c["localita"] = "Borgo"; vera = a.a.scrivi

    def guasta(n, x, versione=False):
        if n.endswith(".md"): raise OSError("disco")
        vera(n, x, versione)
    a.a.scrivi = guasta
    with pytest.raises(OSError): a.approva(dict(config=c))
    a.a.scrivi = vera; assert not a.vista()["in_uso_coerente"] and "Borgo" not in a.a.testo("carta_della_casa.md")
    b = App(str(tmp_path)); assert b.vista()["in_uso_coerente"] and "Borgo" in b.a.testo("carta_della_casa.md")      # al riavvio si ricostruisce dal JSON approvato
