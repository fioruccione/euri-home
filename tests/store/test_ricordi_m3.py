"""M3: proposta, conferma, correzione, rifiuto. Il modello e' finto, lo store e' vero."""
import time

import pytest

from euri_core.continuity import costruisci_capsule
from euri_core.contracts import Turn
from euri_core.recall import recupera
from euri_core.scope import home_scope
from euri_home.ricordi import Ricordi
from euri_home.store_sqlite import SQLiteMemoryStore

H = home_scope()


def prop(turno, cit, fatto, tipo="casa", corregge=""):
    return dict(turno=turno, citazione=cit, fatto=fatto, tipo=tipo, soggetto="casa", corregge=corregge)


def finto(messaggi):
    testo = messaggi[1]["content"]
    out = []
    for i, riga in enumerate(testo.split("\n")):
        n = int(riga[1:riga.index("]")]) if riga.startswith("[") else None
        if "caldaia sta in cantina" in riga: out.append(prop(n, "la caldaia sta in cantina", "La caldaia sta in cantina"))
        if "corro il sabato" in riga: out.append(prop(n, "corro il sabato", "Silvio corre il sabato", "abitudine"))
        if "canale 1" in riga: out.append(prop(n, "il canale 1 e' la linea prese", "Il canale 1 è la linea prese", "impianto"))
    return out


@pytest.fixture
def r(tmp_path):
    st = SQLiteMemoryStore.open(tmp_path, H, create=True)
    t = time.time() - 600
    for i, (a, x) in enumerate((("admin", "la caldaia sta in cantina"), ("admin", "corro il sabato con gli amici"),
                                ("admin", "il canale 1 e' la linea prese"), ("flora", "la caldaia sta in cantina"))):
        st.append_turn(Turn(f"t{i}", H, "user", a, x, t + i, True, "s-" + a), scope=H)
    yield Ricordi(st, H, famiglia=("Silvio", "Flora"), chiedi=finto)
    st.close()


def cerca(r, attore="admin"):
    assert r.cerca(attore, "Silvio")
    for _ in range(200):
        e = r.elenco(attore)
        if not e["ricerca"]["in_corso"]:
            return e
        time.sleep(0.01)
    raise AssertionError("ricerca non finita")


def fatti(voci):
    return [v["fatto"] for v in voci]


def test_giro_completo(r):
    e = cerca(r)
    assert fatti(e["da_confermare"]) == ["La caldaia sta in cantina", "Silvio corre il sabato"]
    assert "1 scartati" in e["ultimo_esito"]                       # il canale 1
    caldaia, corsa = (v["id"] for v in e["da_confermare"])
    r.conferma("admin", caldaia)
    m = r.store.get(caldaia, scope=H)
    assert m.modality == "asserted" and not m.requires_verification
    nuovo = r.correggi("admin", caldaia, "La caldaia sta in garage")
    r.rifiuta("admin", corsa)
    e = r.elenco("admin")
    assert e["da_confermare"] == [] and fatti(e["confermati"]) == ["La caldaia sta in garage"]
    assert r.store.get(caldaia, scope=H).status == "superseded" and r.store.get(nuovo, scope=H).modality == "asserted"
    assert r.store.audit(scope=H) == []
    assert r.turni_superati("admin") == {"t0", "t1"} and r.turni_superati("flora") == set()
    # niente si ripropone, nemmeno rileggendo tutto da capo
    r.store.set_meta("m3.fino_a:admin", "0", scope=H)
    assert cerca(r)["da_confermare"] == []


def test_ognuno_solo_i_suoi(r):
    mid = cerca(r)["da_confermare"][0]["id"]
    assert r.elenco("flora")["da_confermare"] == []
    for f in (lambda: r.conferma("flora", mid), lambda: r.rifiuta("flora", mid), lambda: r.correggi("flora", mid, "altro testo")):
        with pytest.raises(LookupError):
            f()


def test_le_conferme_non_diventano_conversazione(r):
    r.conferma("admin", cerca(r)["da_confermare"][0]["id"])
    cap = costruisci_capsule(r.store, scope=H, actor="admin")
    assert cap.session_id == "s-admin" and not any("Confermo" in t.text for t in cap.turni)
    rec = recupera(r.store, scope=H, actor="admin", query="dove sta la caldaia?")
    assert [f.testo for f in rec.fatti] == ["La caldaia sta in cantina"] and rec.fatti[0].stato == "evidenza"
    assert not any("Confermo" in v.testo for v in rec.verbatim)


def test_modello_in_errore_non_perde_messaggi(r):
    def rotto(_):
        raise OSError("giu'")
    r.chiedi = rotto
    assert "interrotta" in cerca(r)["ultimo_esito"]
    r.chiedi = finto
    assert len(cerca(r)["da_confermare"]) == 2


def test_correzione_vuota_rifiutata(r):
    mid = cerca(r)["da_confermare"][0]["id"]
    with pytest.raises(ValueError):
        r.correggi("admin", mid, "  ")
    assert r.store.get(mid, scope=H).status == "active"


def test_altro_autore_e_doppione(r):
    """Saverio scrive dal profilo di Silvio; la presentazione sta prima dell'ultima ricerca."""
    t = time.time() - 300
    for i, (chi, x) in enumerate((("user", "io sono Flora"), ("assistant", "Ciao Flora!"))):
        r.store.append_turn(Turn(f"f{i}", H, chi, "admin", x, t + i, chi == "user", "s2"), scope=H)
    cerca(r)
    r.store.append_turn(Turn("f2", H, "user", "admin", "corro il sabato con le amiche in centro", t + 5, True, "s2"), scope=H)
    viste = []
    r.chiedi = lambda m: viste.append(m[1]["content"]) or [prop(0, "corro il sabato", "Silvio corre il sabato in centro", "abitudine")]
    e = cerca(r)
    assert "Silvio corre il sabato in centro" not in fatti(e["da_confermare"]) and "scritti da Flora (1)" in e["ultimo_esito"]
    assert "Flora (non è Silvio)" in viste[0]
    r.store.append_turn(Turn("g0", H, "user", "admin", "la caldaia sta giu', in cantina", t + 60, True, "s3"), scope=H)
    r.chiedi = lambda m: [prop(0, "in cantina", "La caldaia in cantina", "impianto")]
    assert fatti(cerca(r)["da_confermare"]).count("La caldaia in cantina") == 0


def test_messaggio_arrivato_in_ritardo_si_legge(r):
    visti = []; r.chiedi = lambda m: visti.append(m[1]["content"]) or []
    cerca(r); t = time.time(); assert len(visti) == 1
    for i, (testo, ora) in enumerate((("scritto dopo", t), ("scritto prima, arrivato dopo", t - 300), ("troppo vecchio", t - 30 * 86400))):
        if i == 1:
            cerca(r); assert "scritto dopo" in visti[-1]                       # il segno ha superato l'ora del ritardatario
        r.store.append_turn(Turn(f"n{i}", H, "user", "admin", testo, ora, True, "s-nuova%d" % i), scope=H)
    n = len(visti); cerca(r)
    assert len(visti) == n + 1 and "scritto prima, arrivato dopo" in visti[-1] and "scritto dopo\n" not in visti[-1] + "\n"
    cerca(r); assert len(visti) == n + 1                                       # e una volta sola


def test_archivio_di_prima_senza_elenco_dei_letti(r):
    """In produzione c'e' solo l'ora: i messaggi gia' letti non si rileggono da capo."""
    visti = []; r.chiedi = lambda m: visti.append(1) or []
    r.store.set_meta("m3.fino_a:admin", repr(time.time()), scope=H); cerca(r); assert not visti
    r.store.append_turn(Turn("n", H, "user", "admin", "nuovo", time.time(), True, "s"), scope=H); cerca(r); assert visti == [1]
