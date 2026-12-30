"""Il verificatore deve cogliere i valori veri ma attribuiti all'entità o grandezza sbagliata."""
from collections import Counter

from euri_home.analyses.verifica_narrazione import copertura_entita, verifica


def _t(media, mi, ma):
    return {"media": {"valore": media}, "minimo": {"valore": mi}, "massimo": {"valore": ma},
            "copertura": 1.0, "provenienza": "testa della valvola"}


TEMP = {"metrica": "temperatura", "risultati": [
    {"zona": "camera_matrimoniale", "nome": "camera matrimoniale", **_t(22.84, 19.9, 27.0)},
    {"zona": "camera_saverio", "nome": "camera di Saverio", **_t(23.5, 20.9, 27.0)}]}
RISC = {"metrica": "riscaldamento", "risultati": [{
    "zona": "soggiorno", "nome": "soggiorno", "disponibile": True, "temperatura": _t(18.8, 17.5, 20.5),
    "setpoint_medio": {"valore": 18.9}, "cambi_setpoint": 14, "copertura": {"setpoint": 1.0},
    "superamento_target": {"ore_sopra": {"valore": 55.0}, "ore_sotto": {"valore": 64.0}, "confronti": 168},
    "richiesta_calore": {"valore": 64.0, "natura": "deduzione"},
    "fasce": {"mattina": {"ore_sopra_target": 12, "ore_sotto_target": 9, "confronti": 42,
                          "temperatura_media": 18.6, "setpoint_medio": 18.7}}}]}


def esiti(testo, dati, casa=""):
    return Counter(r.esito for r in verifica(testo, dati, casa))


def test_associazione_corretta():
    t = ("- **Camera matrimoniale**: media 22,8 °C (min 19,9 / max 27,0 °C), copertura 100%\n"
         "- **Camera di Saverio**: media 23,5 °C, minima 20,9 °C")
    assert set(esiti(t, TEMP)) == {"corretto"}
    assert all(copertura_entita(verifica(t, TEMP), TEMP).values())


def test_valori_scambiati_fra_camere():
    # tutti i numeri "esistono": il vecchio controllo di sola presenza sarebbe passato
    t = "- Camera matrimoniale: media 23,5 °C\n- Camera di Saverio: media 22,8 °C"
    assert esiti(t, TEMP) == {"entita_errata": 2}


def test_grandezza_scambiata():
    assert esiti("Camera matrimoniale: media 19,9 °C", TEMP) == {"grandezza_errata": 1}
    assert esiti("Soggiorno: temperatura media 18,9 °C", RISC) == {"grandezza_errata": 1}


def test_valori_camere_attribuiti_al_soggiorno():
    assert esiti("In soggiorno la media è stata 23,5 °C", TEMP) == {"entita_errata": 1}


def test_inventato_attuale_e_ambiguo():
    assert esiti("Camera matrimoniale: media 25,4 °C", TEMP) == {"sconosciuto": 1}
    assert esiti("Adesso il corridoio segna 18,7 °C", TEMP, "corridoio=18.7 °C") == {"attuale": 1}
    assert esiti("La media è stata 23,5 °C", TEMP) == {"ambiguo": 1}


def test_ore_e_titolo_di_sezione():
    t = ("### Soggiorno\n- setpoint medio 18,9 °C\n- 55 ore sopra il setpoint, 64 ore sotto\n"
         "- mattina: 12 su 42 ore sopra\n- richiesta di calore stimata: 64 ore")
    assert set(esiti(t, RISC)) == {"corretto"}
    assert esiti("Soggiorno: 64 ore sopra il setpoint", RISC) == {"grandezza_errata": 1}


def test_fascia_oraria_scambiata():
    d = {"metrica": "riscaldamento", "risultati": [{**RISC["risultati"][0], "fasce": {
        "notte": {"ore_sopra_target": 0, "ore_sotto_target": 33, "confronti": 42,
                  "temperatura_media": 18.4, "setpoint_medio": 18.8},
        "mattina": RISC["risultati"][0]["fasce"]["mattina"]}}]}
    giusto = "**Soggiorno**\n**Notte (0-6)**\n- media 18,4 °C, setpoint 18,8 °C\n- 33 ore sotto\n"
    assert set(esiti(giusto, d)) == {"corretto"}
    assert esiti("Soggiorno\nNotte: media 18,6 °C", d) == {"fascia_errata": 1}
    assert esiti("Soggiorno: notte 18,4 °C / mattina 18,4 °C", d) == {"corretto": 1, "fascia_errata": 1}
    assert set(esiti("Soggiorno: 55 ore sopra il setpoint e 64 ore sotto", d)) == {"corretto"}


def test_valore_attuale_di_un_altro_termostato():
    casa = ("Clima: Primo piano (termostato WiFi): target(setpoint)=18.0 °C; "
            "Termostato piano terra: modalita'=heat, attuale=18.5 °C, target=19.0 °C")
    assert esiti("Soggiorno: adesso target 18 °C", TEMP, casa) == {"entita_errata": 1}
    assert esiti("Soggiorno: adesso 18,5 °C", TEMP, casa) == {"attuale": 1}
