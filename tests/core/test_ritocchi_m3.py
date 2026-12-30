"""M3: cose che scadono, fatti gia' contenuti in altri, un'altra persona sullo stesso profilo."""
import pytest

from euri_core import estrazione as x
from euri_core.contracts import Turn
from euri_core.scope import home_scope

H = home_scope(); FAM = ("Silvio", "Flora", "Renata", "Saverio")
FAMIGLIA = "La famiglia è composta da Silvio, la moglie Flora, la figlia Renata e il figlio Saverio."


def turni(*testi, passo=60.0):
    return [Turn(f"t{i}", H, "user", "admin", s, 1.7e9 + i * passo, True, "s") for i, s in enumerate(testi)]


def prop(cit, fatto, tipo="possesso", turno=0, **k):
    return dict(turno=turno, citazione=cit, tipo=tipo, soggetto="chi_scrive", fatto=fatto, corregge="", **k)


def uno(testo, fatto, tipo="possesso", **k):
    return x.controlla([prop(testo, fatto, tipo, **k)], turni(testo), attore="admin", nome="Silvio", famiglia=FAM)[0]


@pytest.mark.parametrize("testo,fatto", [
    ("ho ancora gli avanzi di natale", "Silvio ha gli avanzi di Natale in casa"),
    ("in questi giorni lavoro da casa", "Silvio lavora da casa"),
    ("per ora dormo in mansarda", "Silvio dorme in mansarda"),
    ("il latte in frigo è finito", "Il latte è finito"),
])
def test_cose_che_scadono_anche_se_il_modello_le_dice_durevoli(testo, fatto):
    e = uno(testo, fatto, durata="anni")
    assert not e.accettato and "scade" in e.motivo


def test_durata_proposta_dal_modello():
    assert "scade" in uno("ho la macchina dal meccanico", "Silvio ha la macchina dal meccanico", durata="giorni").motivo
    for d in ("mesi", "anni"):
        assert uno("ho un frigo in garage", "Silvio ha un frigo in garage", durata=d).accettato
    assert uno("ho ancora il mac mini del 2014", "Silvio ha un Mac mini del 2014", durata="anni").accettato


def test_gia_contenuto():
    assert x.contenuto("Saverio è il figlio di Silvio.", FAMIGLIA)
    assert not x.contenuto(FAMIGLIA, "Saverio è il figlio di Silvio.")          # il piu' ricco si propone
    assert not x.contenuto("Le valvole sono affidabili", "Le valvole sono poco affidabili")
    assert not x.contenuto("La caldaia non sta in cantina", "La caldaia sta in cantina")
    assert not x.contenuto("Silvio ha 3 gatti", "Silvio ha 2 gatti e un cane")
    assert not x.simili("Silvio ha 3 gatti", "Silvio ha 2 gatti")


def test_chi_scrive():
    t = turni("mangiato troppo", "ciao euri io sono saverio sono il figlio di silvio", "mi piace il ps vr",
              "scusa Euri per Saverio ... sono Silvio", "ho un p100")
    assert x.altri_autori(t, "Silvio", FAM) == {"t1": "Saverio", "t2": "Saverio"}
    assert x.altri_autori(turni("mi chiamo Marco", "ho un cane"), "Silvio", FAM) == {"t0": "Marco", "t1": "Marco"}


@pytest.mark.parametrize("testo", ["sono stanco", "non sono Saverio", "in casa sono Saverio e Renata a giocare",
                                   "mia moglie si chiama Flora", "sono Silvio", "sono il papà di Saverio", "mi chiamo Silvio"])
def test_chi_scrive_niente_falsi_allarmi(testo):
    assert x.altri_autori(turni(testo, "ho un p100"), "Silvio", FAM) == {}


def test_dopo_ore_di_silenzio_torna_il_titolare():
    assert x.altri_autori(turni("sono Saverio", "ho un p100", passo=3 * 3600), "Silvio", FAM) == {"t0": "Saverio"}


def test_parole_di_un_altro_mai_attribuite():
    t = turni("io sono saverio", "sono appassionato di fantascienza")
    altri = x.altri_autori(t, "Silvio", FAM)
    e = x.controlla([prop("sono appassionato di fantascienza", "Silvio è appassionato di Fantascienza", "preferenza", 1)],
                    t, attore="admin", nome="Silvio", famiglia=FAM, altri=altri)[0]
    assert not e.accettato and "Saverio" in e.motivo
    testo = x.messaggi_per_modello(t, "Silvio", altri)[1]["content"]
    assert "[1]" not in testo and "Saverio (non è Silvio): sono appassionato" in testo


def test_chi_scrive_non_e_un_ricordo():
    assert "profilo" in uno("rieccomi, sono Silvio", "L'utente è Silvio", "identita").motivo
    assert uno("mio figlio si chiama Saverio", "Il figlio di Silvio si chiama Saverio", "identita").accettato


def test_nomi_di_casa_anche_se_il_modello_sbaglia_tipo():
    fam = "4 persone mia moglie Flora mia figlia Renata e io"
    assert uno(fam, "La moglie di Silvio si chiama Flora.", "possesso").accettato
    assert not uno("mia moglie Flora ha una bici rossa", "La moglie Flora ha una bici rossa", "possesso").accettato
