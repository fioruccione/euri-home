# Euri Home

[English](README.md) · [Installazione](INSTALL.md) · [Misure e patch CUDA](xavier/cuda/README.md)

Euri è un’assistente di casa in italiano. Puoi parlarle dal telefono, scriverle e riprendere una conversazione del giorno prima. Legge i dati di Home Assistant in sola lettura. Il riconoscimento vocale, Gemma, la sintesi e l’archivio girano sullo stesso Jetson AGX Xavier da 32 GB.

**Anteprima sperimentale per sviluppatori.** Per adattarla alla tua casa servono i modelli, un collegamento a Home Assistant e la configurazione dei sensori. La guida descrive l’installazione manuale su Linux.

## Una domanda di casa

> **Tu** — Quanto è rimasto acceso il riscaldamento ieri in cucina?  
> **Euri** — Due ore e dieci minuti. Mi mancano le letture dalle 15 alle 16.  
> **Tu** — E in soggiorno?

In questo esempio inventato Euri mantiene il riferimento a ieri. Il codice Python calcola i tempi, rileva le lacune e passa a Gemma i risultati da raccontare. Ogni profilo familiare ha i propri ricordi. L’amministratore può approvare con il PIN una descrizione della casa condivisa con la famiglia.

Mentre parli, Euri può preparare la parte della domanda che conosce già. Parakeet v3 trascrive la voce. Appena il filtro lascia passare una frase completa, Paola può iniziare a sintetizzarla mentre Gemma continua a scrivere. Se interrompi Euri, la pagina comunica fino a che punto hai ascoltato.

## Di notte

Puoi chiedere com’è andata la notte. Il codice confronta i dati con le notti precedenti e Gemma li racconta. La [sentinella](xavier/sentinella/) è facoltativa. La accendi tu fino all’ora che scegli e ti avvisa sul telefono quando si muove qualcosa nei punti indicati. L’amministratore può rivedere i movimenti degli ultimi 90 giorni.

## Prestazioni

Sul nostro Xavier, Gemma 4 26B-A4B Q4_K_XL con una bozza MTP e le patch CUDA 3C e 4D ha letto un prompt sintetico di 4.096 token a **358 token/s**. Nella prova di scrittura ha prodotto **30,04 token/s** con una conversazione e **17,13 token/s a persona** con due. I tempi del telefono e della voce si aggiungono a quelli del motore.

Nella [prova 6C con 150 richieste sintetiche](xavier/cuda/8c/README.md), con 2.048 token da leggere senza cache e 128 da scrivere, una bozza MTP ha ridotto il tempo medio per una richiesta singola da **12,25 a 9,99 secondi**. La scrittura ha raggiunto una mediana di **31,06 token/s**. Includendo la lettura, il motore ha prodotto **12,81 token/s**.

[Attesa a voce: cause, correzioni e l’obiettivo mancato (in inglese)](xavier/euri_webapp/LATENCY.md)

## Dati di casa

Usa una rete privata di fiducia. La schermata di accesso mostra i nomi dei profili attivi. Nella versione pubblica la chat degli ospiti esclude le letture della casa, il catalogo, la carta e lo storico. Il servizio elabora l’audio in memoria. La trascrizione e la risposta possono entrare nell’archivio della conversazione. Conserva in privato l’archivio, i file di configurazione, le credenziali, i certificati e i backup.

## Perché Euri?

Chiesi a ChatGPT di scegliersi un nome. Mi propose *Eureka*. Volevo qualcosa di più corto da pronunciare in casa. Così nacque *Euri*.

## Da Euri a Euri Home

Nel 2026, al §6.4 di *Empirical Cognition*, Fiorucci ed Euri lasciavano aperta una domanda. Che cosa succede alla memoria di un’assistente personale quando la usano più persone? In una casa la differenza si vede subito. La temperatura del soggiorno è un dato condiviso. Quello che hai confidato a Euri ieri appartiene alla tua conversazione.

Quattro lavori pubblicati da [Fioruccione](https://github.com/fioruccione) raccontano il percorso.

1. [From Volatile Computation to Persistent Cognition](https://github.com/fioruccione/persistent-cognition) — Stefano Fiorucci ed Euri, 2025. Propone di usare Redis per conservare la memoria tra una sessione e l’altra.
2. [Multi-Phase Memory Architecture](https://github.com/fioruccione/multi-phase-memory-architecture-) — Stefano Fiorucci, 2026. Esplora come rielaborare i ricordi nei periodi di inattività e descrive il rischio di salvare più volte la stessa riflessione.
3. [From Roadmap to Production](https://github.com/fioruccione/empirical-cognition) — Stefano Fiorucci ed Euri, 2026. Documenta gli errori emersi nell’uso quotidiano in laboratorio e le difficoltà nel verificare i numeri ricordati.
4. [Euri 2.13](https://github.com/fioruccione/persistent-cognition-versione-2.13) descrive l’assistente personale in funzione, dalla ricerca nei ricordi al filtro che sceglie quali associazioni emerse a riposo riportare in conversazione.

Il codice di [Euri Core](euri_core/) deriva da una revisione successiva di Euri, la 2.22, identificata nel [NOTICE](NOTICE). Euri Home adotta SQLite per l’archivio e tiene traccia dell’origine dei dati. Se il costo del gas deriva da una stima del consumo, entrambi risalgono alla stessa fonte. Il [test sulla provenienza](tests/core/test_evidence.py) mostra perché contarli come due conferme indipendenti darebbe troppa fiducia alla stima.

[Licenza Apache 2.0](LICENSE) · [Attribuzioni](NOTICE) · [Licenza di llama.cpp](xavier/cuda/LICENSE.llama.cpp)
