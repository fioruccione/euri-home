"""Un test per ogni difetto dell'archivio trovato dall'audit del 26 dicembre 2026."""
from __future__ import annotations

import os
import pathlib
import shutil
import sqlite3
import threading
import time

import pytest

from euri_core.erasure import ErasureSelector
from euri_home.ricordi import Ricordi
from euri_home import store_sqlite
from euri_home.store_sqlite import RipristinoIncompleto, SQLiteMemoryStore, StoreError

from .conftest import HOME, Evidence, MemoryRecord, Provenance, Turn, raw, say


def _fatto(st, chi, testo):
    ref = say(st, chi, testo)
    return st.save(MemoryRecord("", HOME, testo, Provenance("conversation", chi, ref), "probable", "reusable",
                                requires_verification=True, evidence=(Evidence("turn", "turn:" + ref, chi, testo),)), scope=HOME)


def test_lo_stesso_ricordo_di_due_persone(home):
    a, b = _fatto(home, "silvio", "la caldaia sta in cantina"), _fatto(home, "flora", "la caldaia sta in cantina")
    assert a and b and a != b
    assert _fatto(home, "flora", "La caldaia sta in cantina") is None          # della stessa persona no


def test_ricordi_salvati_prima_della_correzione(home):
    from euri_home.store_sqlite import _normalized_hash
    a = _fatto(home, "silvio", "la caldaia sta in cantina")
    with home._maintenance_mode(), home._tx() as c:
        c.execute("UPDATE memories SET content_hash = ? WHERE id = ? AND scope = ?",
                  (_normalized_hash("la caldaia sta in cantina"), a, HOME.value))
    assert _fatto(home, "silvio", "la caldaia sta in cantina") is None and _fatto(home, "flora", "la caldaia sta in cantina")


def test_pulizia_non_dichiarata_se_qualcuno_legge(home, clock):
    ref = say(home, "silvio", "parolasegreta " + "x" * 3000)
    raw(home).execute("PRAGMA busy_timeout = 50")
    altro = sqlite3.connect(str(home.path)); altro.execute("BEGIN"); altro.execute("SELECT count(*) FROM turns").fetchone()
    try:
        esito = home.execute_erasure(home.plan_erasure(ErasureSelector(text="parolasegreta"), scope=HOME), "a" * 32, scope=HOME)
        assert esito["physical_cleanup"] is False
        assert raw(home).execute("SELECT value FROM meta WHERE key = 'cleanup_pending'").fetchone() == ("1",)
    finally:
        altro.rollback(); altro.close()
    assert home.turn(ref, scope=HOME).raw_text == "[rimosso]"
    cartella = home.path.parent; home.close()
    di_nuovo = SQLiteMemoryStore.open(cartella, HOME, clock=clock)              # si completa alla riapertura
    try:
        assert raw(di_nuovo).execute("SELECT value FROM meta WHERE key = 'cleanup_pending'").fetchone() == ("0",)
        assert not any(b"parolasegreta" in f.read_bytes() for f in cartella.iterdir() if f.is_file())
    finally:
        di_nuovo.close()


def _cancella_uno(home):
    say(home, "silvio", "da togliere")
    home.execute_erasure(home.plan_erasure(ErasureSelector(text="da togliere"), scope=HOME), "b" * 32, scope=HOME)


def test_ultima_riga_a_meta_si_mette_da_parte(home, clock):
    _cancella_uno(home); home.close()
    buono = home.journal_path.read_bytes()
    home.journal_path.write_bytes(buono + buono[:40])
    SQLiteMemoryStore.open(home.path.parent, HOME, clock=clock).close()
    assert home.journal_path.read_bytes() == buono
    assert home.journal_path.with_name(home.journal_path.name + ".frammento").read_bytes() == buono[:40] + b"\n"


def test_riga_intera_senza_a_capo_resta_valida(home, clock):
    _cancella_uno(home); home.close()
    buono = home.journal_path.read_bytes(); home.journal_path.write_bytes(buono[:-1])
    SQLiteMemoryStore.open(home.path.parent, HOME, clock=clock).close()
    assert home.journal_path.read_bytes() == buono


def test_disco_pieno_mentre_si_scrive_il_giornale(home, monkeypatch):
    _cancella_uno(home); buono = home.journal_path.read_bytes(); vero = os.write; colpi = []

    def a_meta(fd, dati):
        colpi.append(1)
        if len(colpi) == 1:
            return vero(fd, dati[:25])
        raise OSError(28, "disco pieno")
    ref = say(home, "silvio", "resta qui")
    piano = home.plan_erasure(ErasureSelector(text="resta qui"), scope=HOME)
    monkeypatch.setattr(os, "write", a_meta)
    with pytest.raises(OSError):
        home.execute_erasure(piano, "c" * 32, scope=HOME)
    monkeypatch.undo()
    assert home.journal_path.read_bytes() == buono and home.turn(ref, scope=HOME).raw_text == "resta qui"


@pytest.fixture
def fermo(home, tmp_path):
    """Un archivio come dopo un'interruzione (le ultime modifiche solo nel WAL) e una copia piu' vecchia."""
    copia = home.backup(tmp_path / "b"); ref = say(home, "silvio", "scritto dopo la copia")
    d = tmp_path / "fermo"; d.mkdir()
    for f in home.path.parent.glob(home.path.name + "*"):
        (d / f.name).write_bytes(f.read_bytes())
    assert (d / (home.path.name + "-wal")).stat().st_size > 0
    return d, copia, ref


def _dopo_la_copia(d, ref, clock):
    """True: archivio di prima, False: copia ripristinata. In ogni caso sano e senza resti."""
    st = SQLiteMemoryStore.open(d, HOME, clock=clock)
    try:
        assert raw(st).execute("PRAGMA integrity_check").fetchone() == ("ok",)
        t = st.turn(ref, scope=HOME)
    finally:
        st.close()
    assert not [f.name for f in d.iterdir() if any(x in f.name for x in ("prima-del", "restore", "buttare", "prepar", "rientro"))]
    return t is not None


@pytest.mark.parametrize("guasto", ["scrittura", "copia_rotta", "apertura"])
def test_ripristino_fallito_non_perde_niente(fermo, clock, monkeypatch, guasto):
    d, copia, ref = fermo; arrivati = []
    if guasto == "scrittura":
        def rotto(*a): arrivati.append(1); raise OSError("disco pieno")
        monkeypatch.setattr(pathlib.Path, "write_bytes", rotto); atteso = "disco pieno"
    elif guasto == "copia_rotta":                # intestazione buona, pagine interne azzerate: sempre le stesse
        b = bytearray(copia.read_bytes()); m = len(b) // 2 // 4096 * 4096; b[m:m + 12288] = bytes(12288); copia.write_bytes(b); arrivati.append(1)
        atteso = "danneggiata"
    else:
        def rotto(self, *a):
            arrivati.append(self._conn.execute("SELECT count(*) FROM turns WHERE raw_text = 'scritto dopo la copia'").fetchone()[0])
            raise StoreError("non si apre")
        monkeypatch.setattr(SQLiteMemoryStore, "_setup", rotto); atteso = "non si apre"
    with pytest.raises((OSError, StoreError), match=atteso):
        SQLiteMemoryStore.restore(copia, d, HOME, clock=clock)
    monkeypatch.undo()
    assert arrivati == ([0] if guasto == "apertura" else [1])       # 0: la copia era gia' al suo posto
    assert _dopo_la_copia(d, ref, clock)


def test_ripristino_riuscito(fermo, clock):
    d, copia, ref = fermo
    SQLiteMemoryStore.restore(copia, d, HOME, clock=clock).close()
    assert not _dopo_la_copia(d, ref, clock)


def _muori_al(n):
    """Conta le operazioni sui file e alla n-esima il processo sparisce, senza passare da nessun except."""
    conta = [0]

    def avvolgi(vera):
        def f(*a, **k):
            conta[0] += 1
            if conta[0] == n:
                os._exit(9)
            return vera(*a, **k)
        return f
    os.replace, os.fsync, os.unlink = avvolgi(os.replace), avvolgi(os.fsync), avvolgi(os.unlink)
    shutil.copyfile, pathlib.Path.unlink = avvolgi(shutil.copyfile), avvolgi(pathlib.Path.unlink)


def test_corrente_staccata_in_ogni_punto_del_ripristino(fermo, tmp_path, clock):
    d, copia, ref = fermo; esiti = []
    for n in range(1, 80):
        prova = tmp_path / f"p{n}"; shutil.copytree(d, prova)
        pid = os.fork()
        if pid == 0:
            try:
                _muori_al(n); SQLiteMemoryStore.restore(copia, prova, HOME, clock=clock); os._exit(0)
            finally:
                os._exit(1)
        codice = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]); assert codice in (0, 9), n
        esiti.append(_dopo_la_copia(prova, ref, clock))
        if codice == 0:
            break
    assert codice == 0 and len(esiti) > 10
    assert esiti == sorted(esiti, reverse=True) and esiti[0] and not esiti[-1]     # prima, poi dopo: mai a meta'


def test_rientro_fallito_si_completa_alla_riapertura(fermo, clock, monkeypatch):
    d, copia, ref = fermo; vera = shutil.copyfile
    monkeypatch.setattr(SQLiteMemoryStore, "_setup", lambda *a: (_ for _ in ()).throw(StoreError("no")))

    def rotto(a, b, **k):
        if str(b).endswith(".rientro"):
            raise OSError("errore di lettura")
        return vera(a, b, **k)
    monkeypatch.setattr(shutil, "copyfile", rotto)
    with pytest.raises(RipristinoIncompleto, match="prossima apertura"):
        SQLiteMemoryStore.restore(copia, d, HOME, clock=clock)
    monkeypatch.undo()
    assert _dopo_la_copia(d, ref, clock)


def test_non_si_apre_mentre_si_ripristina(fermo, clock, monkeypatch):
    d, _, _ = fermo; path = SQLiteMemoryStore.path_for(d, HOME)
    monkeypatch.setattr(store_sqlite, "ATTESA_BLOCCO", 0.1)
    with store_sqlite._blocco_ripristino(path, crea=True):
        with pytest.raises(StoreError, match="in corso"):
            SQLiteMemoryStore.open(d, HOME, clock=clock)
    SQLiteMemoryStore.open(d, HOME, clock=clock).close()


@pytest.mark.parametrize("quando", ["supersede", "promote"])
def test_correzione_interrotta_non_lascia_meta(home, monkeypatch, quando):
    r = Ricordi(home, HOME, famiglia=(), chiedi=lambda m: []); mid = _fatto(home, "silvio", "la caldaia sta in cantina")
    r.conferma("silvio", mid); prima = raw(home).execute("SELECT count(*) FROM turns").fetchone()
    monkeypatch.setattr(home, quando, lambda *a, **k: (_ for _ in ()).throw(RuntimeError("interrotto")))
    with pytest.raises(RuntimeError):
        r.correggi("silvio", mid, "La caldaia sta in garage")
    monkeypatch.undo()
    assert [x["fatto"] for x in r.elenco("silvio")["confermati"]] == ["la caldaia sta in cantina"]
    assert not r.elenco("silvio")["da_confermare"] and raw(home).execute("SELECT count(*) FROM turns").fetchone() == prima
    r.correggi("silvio", mid, "La caldaia sta in garage")                       # dopo, funziona
    assert [x["fatto"] for x in r.elenco("silvio")["confermati"]] == ["La caldaia sta in garage"]


def test_insieme_annulla_tutto(home):
    with pytest.raises(RuntimeError):
        with home.insieme(scope=HOME):
            home.append_turn(Turn("t_a", HOME, "user", "silvio", "uno", 1.0), scope=HOME)
            raise RuntimeError
    assert home.turn("t_a", scope=HOME) is None
    say(home, "silvio", "si puo' ancora scrivere")


def test_cancellazione_vietata_dentro_insieme(home, clock):
    ref = say(home, "silvio", "resta qui"); piano = home.plan_erasure(ErasureSelector(text="resta qui"), scope=HOME)
    for vietata in (lambda: home.execute_erasure(piano, "d" * 32, scope=HOME), lambda: home.backup(home.path.parent / "b"),
                    lambda: home.check_fts(scope=HOME)):
        with pytest.raises(StoreError, match="non ammessa"):
            with home.insieme(scope=HOME):
                vietata()
    assert not home.journal_path.exists() and not (home.path.parent / "b").exists()
    d = home.path.parent; home.close()
    st = SQLiteMemoryStore.open(d, HOME, clock=clock)                          # niente da riapplicare
    assert st.turn(ref, scope=HOME).raw_text == "resta qui"; st.close()


def test_insieme_non_conferma_un_errore_ignorato(home):
    ref = say(home, "silvio", "vero"); prima = raw(home).execute("SELECT count(*) FROM memories").fetchone()
    with pytest.raises(StoreError, match="annullate"):
        with home.insieme(scope=HOME):
            home.append_turn(Turn("t_x", HOME, "user", "silvio", "uno", 1.0), scope=HOME)
            try:
                home.save(MemoryRecord("", HOME, "un fatto", Provenance("conversation", "silvio", ref), "probable", "reusable",
                          requires_verification=True, evidence=(Evidence("turn", "turn:inesistente", "silvio", "boh"),)), scope=HOME)
            except Exception:
                pass
            else:
                raise AssertionError("la prova inesistente doveva essere rifiutata")
    assert home.turn("t_x", scope=HOME) is None and raw(home).execute("SELECT count(*) FROM memories").fetchone() == prima


def test_chi_apre_aspetta_chi_sta_scrivendo_il_giornale(home, clock, monkeypatch):
    _cancella_uno(home); say(home, "silvio", "secondo da togliere"); buono = home.journal_path.read_bytes()
    piano = home.plan_erasure(ErasureSelector(text="secondo da togliere"), scope=HOME); vero = os.write; stato = {}

    def apri():
        try:
            SQLiteMemoryStore.open(home.path.parent, HOME, clock=clock).close(); stato["aperto"] = True
        except Exception as e:
            stato["errore"] = e

    def lento(fd, dati):
        if "t" in stato:
            return vero(fd, dati)
        n = vero(fd, dati[:30]); stato["t"] = threading.Thread(target=apri); stato["t"].start(); time.sleep(0.4)
        stato["durante"] = (dict(stato).get("aperto"), home.journal_path.read_bytes()[len(buono):] == dati[:30])
        return n
    monkeypatch.setattr(os, "write", lento)
    home.execute_erasure(piano, "e" * 32, scope=HOME); stato["t"].join(10); monkeypatch.undo()
    assert stato["durante"] == (None, True) and stato.get("aperto") and "errore" not in stato, stato
    righe = home.journal_path.read_bytes(); assert righe.startswith(buono) and righe.count(b"\n") == 2 and righe.endswith(b"\n")
    assert not home.journal_path.with_name(home.journal_path.name + ".frammento").exists()


def test_impronte_vecchie_e_nuove_non_si_confondono(home):
    from euri_home.store_sqlite import _normalized_hash
    a = _fatto(home, "silvio", "flora ama il tè")
    with home._maintenance_mode(), home._tx() as c:                            # com'era prima della correzione
        c.execute("UPDATE memories SET content_hash = ? WHERE id = ? AND scope = ?", (_normalized_hash("flora ama il tè"), a, HOME.value))
    assert _fatto(home, "flora", "ama il tè")
