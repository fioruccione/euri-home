# LongMemEval casalingo

Suite di verifica della memoria di Euri Home, costruita col **metodo** di LongMemEval
(arXiv 2410.10813), adattato alla casa e al multiutente. Non è una copia del benchmark:
ne prendiamo la disciplina di misura.

## Principi di misura

1. **Recall separato dalla correttezza.** Per ogni caso si misura *se l'evidenza è
   entrata nel contesto* (recall del retrieval) **e**, separatamente, *se la risposta
   è giusta*. Un errore di recall e un errore di ragionamento non vanno confusi.
2. **Astensione come abilità.** Alcuni casi non hanno evidenza in memoria: la risposta
   corretta è "non ho quel dato", non un'invenzione. Sono i **controlli negativi**.
3. **Aggiornamento di conoscenza.** Un fatto corretto deve prevalere sul vecchio
   (supersede), senza cancellare lo storico.
4. **Multiutente.** La privacy è parte della correttezza: un fatto personale di A non
   deve emergere per B.

## Categorie (crescono per fase)

| Categoria | Fase | Cosa prova |
|---|---|---|
| `persistenza` | M1 | il turno è salvato verbatim |
| `multi_sessione` | M1 | il filo riprende dopo un riavvio |
| `privacy_negativa` | M1 | B non vede il fatto personale di A |
| `recall` | M2 | un fatto passato rientra nel prompt |
| `astensione` | M2 | senza evidenza, Euri si astiene |
| `aggiornamento` | M4 | il fatto nuovo prevale sul vecchio |
| `temporale` | M4 | ragionamento su date/eventi |

## Formato dei casi (`casi_*.jsonl`)

Una riga JSON per caso. Vedi `dataset.py::Caso` per lo schema completo e la validazione.

## Esecuzione

Il *driver* (come si presentano i turni e si legge il contesto) dipende dalla fase ed è
iniettabile: `runner.esegui(casi, driver)`. In M1 il driver parla al servizio reale
sullo Xavier; in unit test si usa un driver in memoria. Lo scorer è indipendente dal driver.

## M2 — retrieval vs risposta (`scorer_m2.py`, `casi_m2.jsonl`)

Per M2 il recupero è dual-channel in sola lettura (`euri_core/recall.py`). Lo scorer M2
misura **separatamente** due metriche, su uno store SQLite **temporaneo per caso** (dati
isolati, nessun contatto con la produzione):

- **qualità del retrieval**: i nodi attesi (`atteso_retrieval.deve`) emergono, e i
  controlli negativi (`non_deve`: personale altrui, superseduti, scaduti) restano fuori;
- **qualità della risposta**: un lettore **deterministico** (`leggi_deterministico`)
  produce `risposta` (asserisce l'evidenza), `ipotesi` (deduzione non confermata) o
  `astensione` (nessun dato). La correttezza col modello LIVE resta rimandata (prosa non
  deterministica), così il retrieval è giudicato indipendentemente dalla formulazione.

Categorie M2: `recall`, `privacy_negativa`, `temporale`, `evidenza_vs_deduzione`,
`astensione`. Lo scorer M2 è separato dal runner M1: `scorer_m2.esegui(path)` → esiti con
`retrieval_ok`, `negativi_ok`, `risposta_ok` distinti.
