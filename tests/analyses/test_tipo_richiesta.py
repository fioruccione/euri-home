"""Inventario, ragionamento e storico sono tre domande diverse."""
import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from euri_home.analyses import diario as di
from euri_home.analyses import intenti as it

ORA = dt.datetime(2026, 12, 27, 18, 0, tzinfo=ZoneInfo("Europe/Rome")).timestamp()
CASI = {
    "inventario": ["quali sensori puoi leggere?", "che dispositivi vedi in casa?", "quanti sensori hai?", "cosa puoi vedere in casa?",
                   "Euri, elencami i sensori a cui hai accesso", "quali apparecchi controlli?"],
    "ragionamento": [
        "Euri, considerando tutte le informazioni che adesso hai a disposizione, quali collegamenti potresti fare tra sensori diversi per capire "
        "meglio quello che succede in casa? Fammi qualche esempio distinguendo quello che sai da quello che potresti dedurre.",
        "Euri, se il finestrone fosse aperto, il riscaldamento acceso e la temperatura del soggiorno continuasse a scendere, cosa penseresti?",
        "E se contemporaneamente intervenisse l'anti-distacco mentre lavatrice e lavastoviglie sono accese, come interpreteresti la situazione?",
        "cos'è l'anti-distacco?", "come funziona il riscaldamento delle camere?", "perché il climatizzatore si spegne da solo?",
        "quando parte la pompa, quanta corrente assorbe la caldaia?", "Se la lavatrice riparte, vuol dire che ha finito?",
        "Quindi è saltato il quadro?", "le valvole segnano 24 gradi, quindi in camera ci sono 24 gradi?",
        "ogni volta che scatta l'anti-distacco, chi lo riarma?"],
    None: ["buongiorno Euri", "ti spiego perché ho cambiato i sensori", "se vuoi ti racconto una cosa", "cos'è successo a dicembre?",
           "perché ieri abbiamo consumato tanto?", "quali sensori hanno la batteria scarica?", "le stesse cose se possibile", "se puoi, dimmi quali luci sono accese?", "quindi ieri è scattato l'anti-distacco?",
           "quando ha suonato il campanello, e chi era?", "se vieni, porta il vino", "cosa regalo a Flora?"],
}


@pytest.mark.parametrize("atteso,frase", [(k, f) for k, v in CASI.items() for f in v])
def test_tipo(atteso, frase):
    assert it.tipo(frase, di.ha_periodo(frase, ORA), di._NOTE) == atteso


def test_un_caso_immaginato_non_e_storico():
    assert it.ipotetica("se il finestrone fosse aperto?") and not it.ipotetica("se il finestrone è aperto dimmelo")
    assert not di.ha_periodo("se il finestrone fosse aperto?", ORA) and di.ha_periodo("se ieri fosse stato aperto?", ORA)


def test_quando_di_regola_e_quando_di_data():
    assert di.riconosci("quando ha suonato il campanello?", ORA).tema == "eventi"
    assert it.condizione("Quando suona il campanello, si ferma la musica?") and not it.condizione("quando ha suonato il campanello, e quante volte?")


def test_come_funziona_non_e_storico():
    for q in ("come funziona il riscaldamento delle camere?", "cos'è l'anti-distacco?", "a cosa serve la valvola?",
              "la caldaia risulta accesa, quindi sta bruciando gas di sicuro?"):
        assert it.di_regola(q), q
    for q in ("cos'è successo in casa?", "cos'è di particolare a dicembre?", "com'è andato il riscaldamento?", "quanto gas abbiamo usato?",
              "quindi quanto gas abbiamo usato?", "allora, quando ha suonato il campanello?"):
        assert not it.di_regola(q), q


# ---- conversazioni passate e conoscenza tecnica: due fonti diverse
@pytest.mark.parametrize("frase, atteso", [
    ("cosa ti avevo detto dell'anti-distacco?", 'pura'),
    ('ti ricordi chi ti ha spiegato come funzionano le valvole?', 'pura'),
    ("chi te l'ha detto che l'anti-distacco non ferma la lavatrice?", 'pura'),
    ('come fai a sapere che la soglia è 3200 watt?', 'pura'),
    ("te l'ho spiegato io, vero, come funziona l'anti-distacco?", 'mista'),
    ("ieri mi hai detto che l'anti-distacco ferma il forno, giusto?", 'mista'),
    ('è stato babbo a dirti della soglia?', 'mista'),
    ('da chi hai imparato come funziona il riscaldamento delle camere?', 'pura'),
    ("quando ne abbiamo parlato, dell'anti-distacco?", 'pura'),
    ('come ti ho già spiegato, il caminetto riparte da solo, no?', 'mista'),
    ("ti ricordi come funziona l'anti-distacco?", 'mista'),
    ('te lo ricordi?', 'mista'),
    ("come funziona l'anti-distacco?", None),
    ('chi ha fermato la lavastoviglie?', None),
    ('mi hanno detto che domani nevica', None),
    ('ti ho detto che sono stanco', None),
    ('quando è stato aperto il finestrone?', None),
    ('cosa è successo ieri in casa?', None),
    ('come mai la sala è fredda?', None),
    ('dove hai visto 24 gradi?', None),
    ('chi ha suonato il campanello?', None),
    ('sono state accese le luci ieri?', None),
    ('come lo spengo?', None),
])
def test_memoria(frase, atteso):
    assert it.memoria(frase) == atteso


@pytest.mark.parametrize("frase, atteso", [
    ("Ieri mi hai detto che l'anti-distacco ferma il forno, giusto?", "l'anti-distacco ferma il forno, giusto?"),
    ("come ti ho già spiegato, il caminetto riparte da solo, no?", "il caminetto riparte da solo, no?"),
    ("ti ricordi quanto gas abbiamo consumato ieri?", None),       # qui "ieri" è il periodo della domanda
    ("cosa è successo ieri?", None)])
def test_senza_premessa(frase, atteso):
    assert it.senza_premessa(frase).lower() == (atteso or frase).lower()


@pytest.mark.parametrize("frase, atteso", [
    ("a che temperatura parte la caldaia di notte?", True), ("a quanti watt interviene?", True), ("a che ora si spegne la luce?", False),
    ("a che temperatura è arrivata la sala?", False), ("a che temperatura era la sala stanotte?", False)])
def test_soglia_al_presente(frase, atteso):
    assert it.di_regola(frase) is atteso
