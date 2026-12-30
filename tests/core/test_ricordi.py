"""«si parlava di cinema, ricordi?»: il film era scritto ieri, con altre parole (26 dicembre 2026)."""
import pytest

from euri_core.contracts import Turn
from euri_core.erasure import ErasureSelector
from euri_core.ports import FrozenClock
from euri_core.recall import recupera
from euri_core.ricerca_it import chiede_parole_di_euri, chiede_un_ricordo, parole_da_cercare
from euri_core.scope import home_scope
from euri_home.store_sqlite import SQLiteMemoryStore

HOME = home_scope()
T0 = 1_765_000_000.0


@pytest.fixture
def store(tmp_path):
    st = SQLiteMemoryStore.open(tmp_path, HOME, create=True, clock=FrozenClock(T0 + 90000, step=1.0))
    fili = [("a", 0, "admin", "user", "Sì il canale 1 rappresenta il consumo totale delle linee prese di casa"),
            ("b", 5000, "admin", "user", "domani vado a vedere un film .. che dici ?"),
            ("b", 5001, "admin", "assistant", "Bello il cinema! Non conosco film."),
            ("b", 5120, "admin", "user", "se riesco vado a vedere bentornati al sud .."),
            ("b", 5125, "flora", "user", "io preferirei un altro film"),
            ("b", 9000, "admin", "user", "ho cambiato la lampadina"),
            ("c", 80000, "admin", "user", "si parlava di cinema, ti ricordi ?")]
    for i, (s, dt, a, r, x) in enumerate(fili):
        st.append_turn(Turn(f"t{i}", HOME, r, a, x, T0 + dt, r == "user", s), scope=HOME)
    yield st
    st.close()


def _testi(store, q, actor="admin"):
    return [v.testo for v in recupera(store, scope=HOME, actor=actor, query=q, now=T0 + 90000,
                                             cap_verbatim=14).verbatim]


def test_cinema_trova_il_film_e_il_titolo_scritto_dopo(store):
    t = _testi(store, "si parlava di cinema , ricordi ?")
    assert t[0].startswith("domani vado a vedere un film")
    assert any("bentornati al sud" in x for x in t)          # non contiene ne' film ne' cinema
    assert not any("canale 1" in x or "lampadina" in x for x in t)
    assert not any("Non conosco" in x for x in t)             # prima le parole della persona
    assert not any("preferirei" in x for x in t)              # mai quelle di un altro


def test_senza_chiedere_arriva_anche_il_titolo(store):
    t = _testi(store, "stasera andiamo al cinema")[:6]
    assert any("bentornati al sud" in x for x in t)


def test_le_risposte_di_euri_solo_se_servono(store):
    assert any("Non conosco" in x for x in _testi(store, "cosa mi avevi detto del film?"))


def test_niente_argomento_niente_ricordi(store):
    assert _testi(store, "si , ma con te'") == []
    assert _testi(store, "ricordi cosa ti ho detto ieri?") == []


def test_turno_cancellato_non_rientra_come_vicino(store):
    piano = store.plan_erasure(ErasureSelector(actor="admin"), scope=HOME)
    store.execute_erasure(piano, "autorizzazione-test-ricordi", scope=HOME)
    store.append_turn(Turn("t9", HOME, "user", "admin", "stasera film", T0 + 5130, True, "b"), scope=HOME)
    t = _testi(store, "si parlava di cinema , ricordi ?")
    assert t == ["stasera film"]                              # i vicini cancellati non rientrano


@pytest.mark.parametrize("frase,atteso", [
    ("si parlava di cinema , ricordi ?", True), ("ti avevo detto del dentista", True),
    ("Ok euri cosa dicevamo?", True), ("ricordami di spegnere il forno", False),
    ("ricorda che domani ho il dentista", False), ("ho parlato con mia moglie", False),
    ("come va la casa adesso?", False)])
def test_chiede_un_ricordo(frase, atteso):
    assert chiede_un_ricordo(frase) is atteso


def test_parole():
    assert "film" in parole_da_cercare("si parlava di cinema , ricordi ?")
    assert "camere" in parole_da_cercare("com'era la camera?")
    assert parole_da_cercare("ok, ma tu cosa ne dici?") == []
    assert chiede_parole_di_euri("cosa mi avevi consigliato?") and not chiede_parole_di_euri("ti avevo detto")


def test_solo_domanda():
    from euri_core.ricerca_it import solo_domanda
    assert solo_domanda("quando è il mio onomastico?") and solo_domanda("conosci il film in questione ?")
    assert not solo_domanda("domani vado a vedere un film .. che dici ?") and not solo_domanda("la caldaia sta in garage")
