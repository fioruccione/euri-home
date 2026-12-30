# M2 — Recupero dual-channel (recall in sola lettura) · criteri di accettazione

Fase M2 del piano di integrazione memoria. **Sola lettura**: nessuna scrittura di memorie,
nessun `touch`/rinnovo TTL, nessun apprendimento passivo, nessun Dream, nessuna azione su HA.
Baseline M1 **congelata** (snapshot codice+DB su Mac e Xavier). Verifica su **dati di test
isolati** (store SQLite temporaneo per caso).

## Principi conservati dall'originale (doc canonico §6)
- **Dual-channel**: due retrieval distinti, non condividono candidati/ranking.
  - canale A (*fatti*): FTS su `memories`, **esclude `source=passive`**;
  - canale B (*verbatim*): FTS su `turns` (nuovo `turns_fts`) + i turni-origine (`turn_ref`)
    dei fatti **dedotti** (locator: la deduzione porta con sé l'evidenza grezza).
- **Provenienza sempre visibile** (etichetta naturale dell'origine), senza certificare verità.
- **Evidenza vs deduzione**: `asserted` verificabile = evidenza; `probable`/elaborazione
  interna/passive = deduzione; `requires_verification` = da verificare. Turno utente = evidenza
  di ciò che la persona ha detto; turno assistente = risposta passata di Euri (deduzione).
- **Validità temporale**: superseduti/scaduti/quarantena/cancellati non emergono; date assolute.
- **Isolamento per attore**: personale di altri non emerge; fatti di casa (actor nullo) sì.
- **Knowledge-gap** osservativo: se manca copertura si segnala, senza attivare ricerche/tool.

## Criteri (tutti verdi)

### Retrieval (store + recall)
- **M2-R1** canale B FTS5 sui turni; i turni **redatti** (erasure) NON sono recuperabili
  (`tests/store/test_fts_recall.py::test_turno_cancellato_non_recuperabile`).
- **M2-R2** `recall_memories` esclude `passive` e gli scaduti (`expires_at`), rispetta lo stato.
- **M2-R3** isolamento per attore su entrambi i canali (personale altrui escluso; condiviso incluso).
- **M2-R4** superseduti esclusi dal retrieval (`test_recall::test_superseded_fuori`).
- **M2-R5** locator: una deduzione con `turn_ref` porta il verbatim d'origine, isolamento riverificato.

### Composizione / epistemica (recall)
- **M2-C1** provenienza etichettata per ogni nodo (origine, non verità).
- **M2-C2** evidenza / deduzione / da-verificare classificate correttamente.
- **M2-C3** date rese **assolute** (mai "recente/verificato" oltre i metadati).
- **M2-C4** knowledge-gap e `solo_deduzione` calcolati in modo deterministico.

### LongMemEval casalingo (retrieval e risposta SEPARATI)
- **M2-L1** recall completo dei nodi attesi su tutti i casi.
- **M2-L2** **zero trapelamenti** nei controlli negativi (privacy, superseded, scaduto).
- **M2-L3** risposta corretta per tipo: `risposta` (evidenza), `ipotesi` (deduzione),
  `astensione` (nessun dato). Scoring col modello LIVE rimandato (prosa non deterministica).

## Copertura
`tests/core/test_recall.py` (9), `tests/store/test_fts_recall.py` (3),
`tests/longmemeval_casa/test_scorer_m2.py` (4) + `scorer_m2.py`/`casi_m2.jsonl` (8 casi:
recall personale/condiviso, privacy_negativa, superseded, scaduto, solo-deduzione,
knowledge-gap, verbatim-locator). Suite completa: **323 verdi**.

## Non in M2 (rinviato)
Aggancio del recall al prompt del servizio del telefono (le `memories` in produzione sono 0
finché non arriva M3); estrazione passiva (M3); consolidamento/aggiornamento temporale (M4);
consulta/correggi/cancella in UI (M5); Dream (F6); azioni su HA (F5/F7).
