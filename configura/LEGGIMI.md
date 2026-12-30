# Configurazione guidata

    python3 -m configura.servizio CARTELLA

Si apre dal collegamento mostrato all'avvio, solo dallo stesso computer. Legge da Home Assistant nomi, tipi e aree degli apparecchi; non comanda nulla e non modifica Home Assistant. Le stanze possono non essere configurate in Home Assistant: sono soltanto un indizio, decide la persona.

Nella cartella scrive `bozza.json`, `trovati.json`, `collegamento.json` (con il token, leggibile solo dall'utente) e, dopo l'approvazione, `casa_configurata.json` e `carta_della_casa.md`, conservando le versioni precedenti in `versioni/`.

Dentro Euri la stessa pagina sta in `/configura/`, se `EURI_CONFIGURA` indica la cartella dei dati: entra solo l'amministratore, e collegare Home Assistant o approvare la carta richiede il suo PIN. La carta approvata vale dalla domanda successiva, se `EURI_CARTA` indica `carta_della_casa.md` in quella cartella.

Non ancora fatto: la configurazione non genera `casa.json` (zone, catalogo, parole riconosciute, schede dell'impianto).
