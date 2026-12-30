"""M3: il modello propone, il codice decide. Proposte finte, comprese quelle sbagliate apposta."""
import datetime as dt

import pytest

from euri_core.contracts import Turn
from euri_core.estrazione import controlla, messaggi_per_modello
from euri_core.scope import home_scope

H = home_scope(); T = dt.datetime(2026, 12, 25, 22, 10).timestamp()


def u(testo, ref="u", actor="admin", role="user"):
    return Turn(ref, H, role, actor, testo, T, trusted=(role == "user"), conversation_id="s")


def p(cit, fatto, tipo="casa", turno=0, soggetto="chi_scrive"):
    return dict(turno=turno, citazione=cit, tipo=tipo, soggetto=soggetto, fatto=fatto, corregge="")


def uno(testo, *a, **k):
    return controlla([p(*a, **k)], [u(testo)], attore="admin", nome="Silvio", famiglia=("Flora",))[0]


def test_onomastico_con_data_dal_calendario():
    e = uno("Quindi domani e' il mio onomastoco", "domani e' il mio onomastoco",
            "L'onomastico di Silvio è il 26 dicembre", "ricorrenza")
    assert e.accettato and e.motivo == "da confermare"
    e = uno("Quindi domani e' il mio onomastoco", "il mio onomastoco", "L'onomastico di Silvio è il 26/12/2026.", "ricorrenza")
    assert e.accettato and e.fatto == "L'onomastico di Silvio è il 26 dicembre."


@pytest.mark.parametrize("testo,cit,fatto,tipo,motivo", [
    ("Il canale 1 è il totale", "il canale 2 è il totale", "Il canale 2 è il totale", "impianto", "citazione"),
    ("La caldaia è in cantina?", "La caldaia è in cantina", "La caldaia è in cantina", "impianto", "domanda"),
    ("il mio pin è 1234 non dirlo", "il mio pin è 1234", "Il codice di Silvio è 1234", "identita", "segreto"),
    ("il codice dell'allarme è 4471, mi raccomando", "il codice dell'allarme è 4471", "Il codice dell'allarme è 4471", "impianto", "segreto"),
    ("Saverio è allergico alle fragole", "Saverio è allergico alle fragole", "Saverio è allergico alle fragole", "preferenza", "salute"),
    ("a Flora piace il fresco", "a Flora piace il fresco", "A Flora piace il fresco", "preferenza", "altra persona"),
    ("il piano è rimasto a 17 gradi", "il piano è rimasto a 17 gradi", "Il piano sta a 17 gradi", "casa", "misura"),
    ("domani vado a vedere un film", "vado a vedere un film", "Silvio va al cinema", "programma", "programma"),
    ("ho mangiato troppo ieri sera", "ho mangiato troppo", "Ieri Silvio ha mangiato troppo", "abitudine", "giorno"),
    ("se avessi un cane sarei felice", "se avessi un cane", "Silvio ha un cane", "possesso", "ipotesi"),
    ("mia figlia studia a casa", "mia figlia studia", "La figlia Giulia studia", "relazione", "Giulia"),
])
def test_scarti(testo, cit, fatto, tipo, motivo):
    e = uno(testo, cit, fatto, tipo)
    assert not e.accettato and motivo in e.motivo


def test_correzione_sostituisce():
    turni = [u("la caldaia sta in cantina", "a"), u("mi sono sbagliato, la caldaia sta in garage", "b")]
    b = dict(p("la caldaia sta in garage", "La caldaia sta in garage", turno=1), corregge="la caldaia sta in cantina")
    e = controlla([p("la caldaia sta in cantina", "La caldaia sta in cantina"), b], turni, attore="admin", nome="Silvio")
    assert e[1].sostituisce == e[0]


def test_affermazione_dopo_una_domanda_e_numeri_attaccati():
    assert uno("sai che odio il caffè? lo prendo sempre con due zuccheri", "sai che odio il caffè? lo prendo sempre con due zuccheri",
               "Silvio prende il caffè con due zuccheri", "abitudine").accettato
    assert uno("ho un p100 16core zen3", "ho un p100 16core zen3", "Silvio ha un P100 con 16 core", "possesso").accettato


def test_famiglia_si_segreto_no():
    fam = "No 4 persone mia moglie Flora mia figlia Renata"
    assert controlla([p(fam, "La famiglia comprende la moglie Flora e la figlia Renata", "casa", soggetto="famiglia")],
                     [u(fam)], attore="admin", nome="Silvio", famiglia=("Flora", "Renata"))[0].accettato
    t = "avevo fatto girare il tuo codice su un thinkstation p100 32core"
    assert uno(t, t, "Silvio ha un thinkstation P100", "possesso").accettato
    assert "segreto" in uno("la cassaforte si apre con 7-7-2-1", "la cassaforte si apre con 7-7-2-1", "La cassaforte si apre", "casa").motivo
    assert not uno("è una Vaillant, non ricordo", "è una Vaillant, non ricordo", "Silvio non ricorda la marca", "impianto").accettato


def test_euri_e_altri_attori_non_sono_prova():
    turni = [u("La caldaia è in cantina", role="assistant"), u("La caldaia è in cantina", actor="flora")]
    e = controlla([p("La caldaia è in cantina", "La caldaia è in cantina", turno=i) for i in (0, 1, 9)],
                  turni, attore="admin", nome="Silvio")
    assert [x.accettato for x in e] == [False] * 3


def test_stesso_fatto_due_prove():
    turni = [u("la lavatrice sta in garage", "a"), u("ripeto, la lavatrice sta in garage", "b")]
    e = controlla([p("la lavatrice sta in garage", "La lavatrice sta in garage", turno=i) for i in (0, 1)],
                  turni, attore="admin", nome="Silvio")
    assert len(e) == 1 and len(e[0].altre_prove) == 1


def test_prompt_distingue_le_righe():
    m = messaggi_per_modello([u("ciao"), u("x" * 900, role="assistant")], "Silvio")[1]["content"]
    assert m.startswith("[0] Silvio (25/12/2026 22:10): ciao\nEuri: ") and len(m) < 300


def test_proposte_malformate():
    assert controlla("boh", [u("ciao")], attore="admin", nome="S") == []
    assert controlla([1, None], [u("ciao")], attore="admin", nome="S") == []
