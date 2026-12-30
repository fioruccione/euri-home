"""Archivio SQLite di Euri Home: implementa ``MemoryStore`` (§3.1, §4, §5 della v0.2).

Sostituisce Redis/RediSearch di Euri. Le sette difese dello scope (§5):

1. un file per scope (``home.db``, ``home_experiment_<slug>.db``);
2. ``meta.instance_scope`` controllato all'apertura;
3. ``CHECK (scope = '<letterale>')`` generato su ogni tabella con dati;
4. chiavi esterne composte ``(id, scope)`` e FTS con join su ``rowid`` *e* ``scope``;
5. ``set_authorizer``: niente ATTACH/DETACH, PRAGMA in scrittura o tabelle sconosciute;
6. ``scope`` obbligatorio e con nome in ogni metodo pubblico, ``save()`` compreso;
7. test comportamentali in ``tests/store``.

Cancellazione dei dati personali (§4.5): piano calcolato dal nucleo, esecuzione in
una sola transazione, pulizia fisica (FTS ricostruito, checkpoint del WAL, VACUUM
con ``secure_delete``), giornale delle cancellazioni accanto al database (solo id,
conteggi e hash) riapplicato automaticamente all'apertura, quindi anche dopo il
ripristino di un backup.

Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import contextlib
import datetime as _dt
import hashlib
import json
import fcntl
import os
import shutil
import pathlib
import re
import sqlite3
import time
from typing import Any, Iterable, Iterator

from euri_core import guard
from euri_core.contracts import (
    FACT_DURABILITY, FACT_MODALITIES, MODEL_OUTPUT_SOURCES, SOURCES, Evidence, MemoryRecord,
    Provenance, Turn,
)
from euri_core.erasure import (
    ErasurePlan, ErasureSelector, MemoryView, TurnView, erasure_log_entry, verify_plan_hash,
)
from euri_core.erasure import plan_erasure as core_plan_erasure
from euri_core.evidence import (
    EvidenceContext, LineageError, LineageNode, PromotionDecision, check_acyclic,
    promotion_decision, resolve_origin, validate_turn_evidence,
)
from euri_core.policy import DEFAULT_POLICY, Policy
from euri_core.ports import SYSTEM_CLOCK, Clock
from euri_core.scope import Scope, ScopeViolation, require_same_scope

SCHEMA_VERSION = "2"
SUPPORTED_UPGRADES = {"1": "2"}
ORIGIN = "euri@f59ad17"
REDACTED = "[rimosso]"
KNOWLEDGE_CLASSES = ("fact", "observation", "correlation", "causal_hypothesis",
                     "experimental_result")
STATUSES = ("active", "superseded", "quarantined", "expired", "erased")
EVIDENCE_KINDS = ("turn", "ha_event", "statistic", "meter_reading", "user_confirmation", "memory")
RELATIONS = ("new", "supports", "contradicts")
#: Prefissi che il codice risolve da solo: non si registrano in ``source_lineage``.
RESERVED_PREFIXES = ("turn:", "memory:")
_SCOPE_LITERAL_RE = re.compile(r"[a-z0-9_:]+")
_MAX_LIMIT = 100


class StoreError(RuntimeError):
    """Errore generico dell'archivio."""


class EvidenceRejected(ValueError):
    """Un'evidenza non supera la verifica deterministica: non viene salvata."""


class ErasureRefused(RuntimeError):
    """La cancellazione non parte: piano alterato, scaduto o autorizzazione non valida."""


# ============================================================================ schema


def _lit(scope: Scope) -> str:
    """Letterale SQL dello scope. ``Scope`` e' gia' validato; il controllo e' una seconda rete."""
    if not _SCOPE_LITERAL_RE.fullmatch(scope.value):
        raise ScopeViolation(f"scope non utilizzabile come letterale: {scope.value!r}")
    return "'" + scope.value + "'"


def _ddl(scope: Scope) -> list[str]:
    """DDL generato alla creazione del file: il CHECK porta lo scope dell'istanza (§4.2)."""
    s = _lit(scope)
    chk = f"scope TEXT NOT NULL CHECK (scope = {s})"

    def inlist(values: Iterable[str]) -> str:
        return ", ".join("'" + v + "'" for v in values)

    return [
        "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
        f"""CREATE TABLE turns (
          turn_ref   TEXT NOT NULL,
          {chk},
          session_id TEXT, actor TEXT,
          role       TEXT NOT NULL CHECK (role IN ('user','assistant')),
          raw_text   TEXT NOT NULL,
          trusted    INTEGER NOT NULL DEFAULT 0,
          created_at REAL NOT NULL,
          redacted_at REAL,
          PRIMARY KEY (turn_ref, scope))""",
        f"""CREATE TABLE memories (
          id TEXT NOT NULL,
          {chk},
          content TEXT NOT NULL, content_hash TEXT NOT NULL,
          category TEXT, memory_kind TEXT, domain TEXT,
          knowledge_class TEXT NOT NULL DEFAULT 'fact'
              CHECK (knowledge_class IN ({inlist(KNOWLEDGE_CLASSES)})),
          modality TEXT NOT NULL CHECK (modality IN ({inlist(sorted(FACT_MODALITIES))})),
          durability TEXT NOT NULL CHECK (durability IN ({inlist(sorted(FACT_DURABILITY))})),
          source TEXT NOT NULL CHECK (source IN ({inlist(sorted(SOURCES))})),
          actor TEXT,
          turn_ref TEXT,
          ha_context_id TEXT,
          requires_verification INTEGER NOT NULL DEFAULT 0,
          consolidation_risk TEXT NOT NULL DEFAULT 'ok'
              CHECK (consolidation_risk IN ('ok','watch','high')),
          provenance_stale INTEGER NOT NULL DEFAULT 0,
          safety_flag TEXT NOT NULL DEFAULT '[]',
          status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ({inlist(STATUSES)})),
          superseded_by TEXT,
          created_at REAL NOT NULL, asserted_at REAL, event_start REAL, event_end REAL,
          expires_at REAL,
          recalled_count INTEGER NOT NULL DEFAULT 0, last_recalled_at REAL,
          axes TEXT, temporal_context TEXT, context_meta TEXT,
          CHECK (status <> 'erased' OR content = ''),
          PRIMARY KEY (id, scope),
          FOREIGN KEY (turn_ref, scope)      REFERENCES turns(turn_ref, scope),
          FOREIGN KEY (superseded_by, scope) REFERENCES memories(id, scope))""",
        "CREATE UNIQUE INDEX memories_idem ON memories(scope, source, content_hash) "
        "WHERE status = 'active'",
        "CREATE INDEX memories_time ON memories(scope, status, created_at)",
        f"""CREATE TABLE memory_derivation (
          memory_id TEXT NOT NULL, parent_id TEXT NOT NULL, {chk},
          CHECK (memory_id <> parent_id),
          PRIMARY KEY (memory_id, parent_id, scope),
          FOREIGN KEY (memory_id, scope) REFERENCES memories(id, scope),
          FOREIGN KEY (parent_id, scope) REFERENCES memories(id, scope))""",
        f"""CREATE TABLE source_lineage (
          source_id   TEXT NOT NULL,
          {chk},
          parent_id   TEXT,
          is_primary  INTEGER NOT NULL CHECK (is_primary IN (0,1)),
          is_estimate INTEGER NOT NULL DEFAULT 0 CHECK (is_estimate IN (0,1)),
          CHECK (parent_id IS NULL OR parent_id <> source_id),
          PRIMARY KEY (source_id, scope),
          FOREIGN KEY (parent_id, scope) REFERENCES source_lineage(source_id, scope))""",
        f"""CREATE TABLE evidence (
          id TEXT NOT NULL, memory_id TEXT NOT NULL, {chk},
          kind TEXT NOT NULL CHECK (kind IN ({inlist(EVIDENCE_KINDS)})),
          ref TEXT NOT NULL, origin_id TEXT NOT NULL, actor TEXT,
          quote TEXT, value REAL,
          relation TEXT NOT NULL CHECK (relation IN ({inlist(RELATIONS)})),
          observed_at REAL NOT NULL DEFAULT 0,
          validated_at REAL NOT NULL,
          turn_ref TEXT, ref_memory_id TEXT,
          PRIMARY KEY (id, scope),
          UNIQUE (memory_id, ref, scope),
          FOREIGN KEY (memory_id, scope)     REFERENCES memories(id, scope),
          FOREIGN KEY (turn_ref, scope)      REFERENCES turns(turn_ref, scope),
          FOREIGN KEY (ref_memory_id, scope) REFERENCES memories(id, scope))""",
        "CREATE INDEX evidence_turn ON evidence(turn_ref, scope)",
        "CREATE INDEX evidence_refmem ON evidence(ref_memory_id, scope)",
        f"""CREATE TABLE erasure_log (
          id TEXT NOT NULL, {chk},
          authorization_id TEXT NOT NULL UNIQUE,
          executed_at REAL NOT NULL,
          state TEXT NOT NULL CHECK (state IN ('in_progress','done')),
          counts TEXT NOT NULL,
          reapplied INTEGER NOT NULL DEFAULT 0,
          PRIMARY KEY (id, scope))""",
        f"""CREATE TABLE erasure_log_items (
          erasure_id TEXT NOT NULL, {chk},
          item_kind TEXT NOT NULL CHECK (item_kind IN ('turn','memory_erase','memory_downgrade')),
          item_id TEXT NOT NULL,
          PRIMARY KEY (erasure_id, item_kind, item_id, scope),
          FOREIGN KEY (erasure_id, scope) REFERENCES erasure_log(id, scope))""",
        # ---------------------------------------------------------------- FTS (§4.3)
        """CREATE VIRTUAL TABLE memories_fts USING fts5(
          content, scope UNINDEXED,
          content='memories', content_rowid='rowid',
          tokenize='unicode61 remove_diacritics 2')""",
        """CREATE TRIGGER memories_ai AFTER INSERT ON memories BEGIN
          INSERT INTO memories_fts(rowid, content, scope) VALUES (new.rowid, new.content, new.scope);
        END""",
        """CREATE TRIGGER memories_ad AFTER DELETE ON memories BEGIN
          INSERT INTO memories_fts(memories_fts, rowid, content, scope)
          VALUES ('delete', old.rowid, old.content, old.scope);
        END""",
        """CREATE TRIGGER memories_au AFTER UPDATE OF content, scope ON memories BEGIN
          INSERT INTO memories_fts(memories_fts, rowid, content, scope)
          VALUES ('delete', old.rowid, old.content, old.scope);
          INSERT INTO memories_fts(rowid, content, scope) VALUES (new.rowid, new.content, new.scope);
        END""",
        # ----------------------------------------------------- immutabilita' (§4.2, §4.5)
        """CREATE TRIGGER turns_no_delete BEFORE DELETE ON turns BEGIN
          SELECT RAISE(ABORT, 'turns: solo aggiunta');
        END""",
        f"""CREATE TRIGGER turns_redact_only BEFORE UPDATE ON turns
        WHEN NOT (
          NEW.turn_ref = OLD.turn_ref AND NEW.scope = OLD.scope AND NEW.role = OLD.role
          AND NEW.created_at = OLD.created_at AND NEW.trusted = OLD.trusted
          AND OLD.redacted_at IS NULL
          AND NEW.raw_text = '{REDACTED}' AND NEW.redacted_at IS NOT NULL
          AND NEW.actor IS NULL AND NEW.session_id IS NULL
          AND EXISTS (SELECT 1 FROM erasure_log_items i
                      JOIN erasure_log l ON l.id = i.erasure_id AND l.scope = i.scope
                      WHERE i.item_kind = 'turn' AND i.item_id = OLD.turn_ref
                        AND i.scope = OLD.scope AND l.state = 'in_progress'))
        BEGIN
          SELECT RAISE(ABORT, 'turns: modifica non autorizzata');
        END""",
        """CREATE TRIGGER memories_no_delete BEFORE DELETE ON memories BEGIN
          SELECT RAISE(ABORT, 'memories: si cancellano svuotandole, non eliminando la riga');
        END""",
        """CREATE TRIGGER memories_erased_final BEFORE UPDATE ON memories
        WHEN OLD.status = 'erased' BEGIN
          SELECT RAISE(ABORT, 'memories: una memoria cancellata non torna indietro');
        END""",
        """CREATE TRIGGER lineage_immutable BEFORE UPDATE ON source_lineage BEGIN
          SELECT RAISE(ABORT, 'source_lineage: righe immutabili');
        END""",
        """CREATE TRIGGER erasure_log_append_only BEFORE DELETE ON erasure_log BEGIN
          SELECT RAISE(ABORT, 'erasure_log: solo aggiunta');
        END""",
    ]


def _ddl_v2(scope: Scope) -> list[str]:
    """Schema v2 (F3): serie dei sensori, letture, interventi, acquisizioni, resoconti."""
    chk = f"scope TEXT NOT NULL CHECK (scope = {_lit(scope)})"
    return [
        f"""CREATE TABLE samples_raw (
          entity_id TEXT NOT NULL, {chk}, ts REAL NOT NULL,
          value REAL,                              -- NULL = unavailable/unknown
          PRIMARY KEY (entity_id, ts, scope)) WITHOUT ROWID""",
        f"""CREATE TABLE samples_hourly (
          entity_id TEXT NOT NULL, {chk}, start_ts REAL NOT NULL,
          mean REAL, min REAL, max REAL, state REAL, sum REAL, change REAL,
          unit TEXT NOT NULL, fetched_at REAL NOT NULL,
          PRIMARY KEY (entity_id, start_ts, scope)) WITHOUT ROWID""",
        f"""CREATE TABLE attr_changes (
          entity_id TEXT NOT NULL, {chk}, ts REAL NOT NULL, attribute TEXT NOT NULL,
          value TEXT,
          PRIMARY KEY (entity_id, attribute, ts, scope)) WITHOUT ROWID""",
        f"""CREATE TABLE ha_changes (
          id TEXT NOT NULL, {chk}, entity_id TEXT NOT NULL, ts REAL NOT NULL,
          origin TEXT NOT NULL CHECK (origin IN
              ('manuale','automazione','euri','dispositivo','sconosciuta')),
          what TEXT NOT NULL, context_id TEXT,
          PRIMARY KEY (id, scope))""",
        "CREATE INDEX ha_changes_time ON ha_changes(scope, ts)",
        f"""CREATE TABLE entity_status (
          entity_id TEXT NOT NULL, {chk}, state TEXT, unit TEXT,
          last_changed REAL, last_updated REAL, fetched_at REAL NOT NULL,
          PRIMARY KEY (entity_id, scope))""",
        f"""CREATE TABLE readings (
          id TEXT NOT NULL, {chk}, meter TEXT NOT NULL, ts REAL NOT NULL,
          value REAL NOT NULL, unit TEXT NOT NULL, actor TEXT,
          status TEXT NOT NULL CHECK (status IN ('ok','sospetta')),
          reasons TEXT NOT NULL DEFAULT '[]', created_at REAL NOT NULL,
          PRIMARY KEY (id, scope),
          UNIQUE (meter, ts, scope))""",
        f"""CREATE TABLE ingest_checkpoints (
          stream TEXT NOT NULL, entity_id TEXT NOT NULL, {chk},
          until_ts REAL NOT NULL, updated_at REAL NOT NULL,
          PRIMARY KEY (stream, entity_id, scope))""",
        f"""CREATE TABLE ingest_runs (
          id TEXT NOT NULL, {chk}, started_at REAL NOT NULL, ended_at REAL,
          status TEXT NOT NULL CHECK (status IN ('in_corso','ok','parziale','fallito')),
          detail TEXT NOT NULL DEFAULT '{{}}',
          PRIMARY KEY (id, scope))""",
        f"""CREATE TABLE daily_reports (
          day TEXT NOT NULL, {chk}, version TEXT NOT NULL,
          input_hash TEXT NOT NULL, content_hash TEXT NOT NULL, body TEXT NOT NULL,
          data TEXT NOT NULL,
          PRIMARY KEY (day, version, scope))""",
    ]


DATA_TABLES = ("turns", "memories", "memory_derivation", "source_lineage", "evidence",
               "erasure_log", "erasure_log_items", "samples_raw", "samples_hourly",
               "attr_changes", "ha_changes", "entity_status", "readings", "ingest_checkpoints",
               "ingest_runs", "daily_reports")
FTS_SHADOW = ("memories_fts_data", "memories_fts_idx", "memories_fts_docsize",
              "memories_fts_config", "memories_fts_content",
              "turns_fts_data", "turns_fts_idx", "turns_fts_docsize",
              "turns_fts_config", "turns_fts_content")
KNOWN_TABLES = frozenset(("meta", "memories_fts", "turns_fts", "sqlite_master", "sqlite_schema",
                          *DATA_TABLES, *FTS_SHADOW))
READ_PRAGMAS = frozenset({"integrity_check", "quick_check", "foreign_key_check", "foreign_keys",
                          "journal_mode", "secure_delete", "data_version", "page_count",
                          "freelist_count", "schema_version", "user_version", "table_info"})


def _normalized_hash(content: str) -> str:
    """Idempotenza come Euri (``memory_manager``): testo minuscolo, spazi compattati."""
    normalized = " ".join((content or "").lower().split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _impronta_personale(actor: str, content: str) -> str:
    """Impronta di un ricordo di qualcuno. ``\x1f`` non puo' comparire in un testo normalizzato (vale come
    spazio) e il prefisso la distingue da quelle vecchie: nessuna ambiguita' tra «di chi» e «cosa»."""
    normalized = " ".join((content or "").lower().split())
    return "v2:" + hashlib.sha256(f"{actor}\x1f{normalized}".encode("utf-8")).hexdigest()


def _fts_query(text: str) -> str | None:
    """Ogni parola diventa una stringa FTS tra virgolette: nessuna sintassi passa dall'utente."""
    words = re.findall(r"\w+", text or "", flags=re.UNICODE)
    if not words:
        return None
    return " OR ".join('"' + w.replace('"', '""') + '"' for w in words[:32])


# ======================================================================== ripristino


class RipristinoIncompleto(StoreError):
    """Il ripristino e' fallito e anche il rientro: l'archivio di prima e' salvo, ma da parte."""


_FILE = ("", "-wal", "-shm")
ATTESA_BLOCCO = 5.0


def _da_parte(path: pathlib.Path) -> pathlib.Path:
    return path.with_name(path.name + ".prima-del-ripristino")


def _fsync(p: pathlib.Path) -> None:
    fd = os.open(p, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextlib.contextmanager
def _blocco_ripristino(path: pathlib.Path, crea: bool = False) -> Iterator[None]:
    """Un ripristino per volta, e nessuna apertura nel mezzo. Il blocco cade da solo se il processo muore.

    Chi apre soltanto non crea niente: il file di blocco nasce col primo ripristino."""
    blocco = path.with_name(path.name + ".ripristino.lock")
    if not crea and not blocco.exists():
        yield
        return
    fd = os.open(blocco, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        scade = time.monotonic() + ATTESA_BLOCCO    # due aperture insieme si aspettano, e' un istante
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError as exc:
                if time.monotonic() > scade:
                    raise StoreError("ripristino dell'archivio in corso") from exc
                time.sleep(0.05)
        yield
    finally:
        os.close(fd)


def _metti_da_parte(path: pathlib.Path) -> None:
    """Una copia completa dell'archivio attuale, WAL compreso, che compare tutta insieme."""
    if not path.exists():
        return
    prep = path.with_name(path.name + ".in-preparazione")
    shutil.rmtree(prep, ignore_errors=True)
    prep.mkdir(mode=0o700)
    try:
        for x in _FILE:
            f = path.with_name(path.name + x)
            if f.exists():
                shutil.copyfile(f, prep / f.name)
                os.chmod(prep / f.name, 0o600)
                _fsync(prep / f.name)
        _fsync(prep)
        os.replace(prep, _da_parte(path))
        _fsync(path.parent)
    except BaseException:
        shutil.rmtree(prep, ignore_errors=True)
        raise


def _annulla_ripristino_interrotto(path: pathlib.Path) -> None:
    """Rimette l'archivio di prima, se un ripristino non e' arrivato in fondo. Si puo' ripetere: la
    cartella resta intera finche' tutto non e' tornato al suo posto."""
    for x in (".in-preparazione", ".da-buttare"):       # resti senza valore, ma con dati dentro
        shutil.rmtree(path.with_name(path.name + x), ignore_errors=True)
    for x in (".restore", ".rientro"):
        path.with_name(path.name + x).unlink(missing_ok=True)
    parte = _da_parte(path)
    if not parte.is_dir():
        return
    for x in ("-wal", "-shm"):
        path.with_name(path.name + x).unlink(missing_ok=True)
    for x in _FILE:
        if (parte / (path.name + x)).exists():
            tmp = path.with_name(path.name + ".rientro")
            shutil.copyfile(parte / (path.name + x), tmp)
            os.chmod(tmp, 0o600)
            _fsync(tmp)
            os.replace(tmp, path.with_name(path.name + x))
    _fsync(path.parent)
    _ripristino_riuscito(path)


def _ripristino_riuscito(path: pathlib.Path) -> None:
    """La rinomina e' il punto di non ritorno. La cartella contiene anche cio' che il giornale ha
    cancellato: se non si riesce a buttarla subito, ci riprova la prossima apertura."""
    parte = _da_parte(path)
    if parte.is_dir():
        via = path.with_name(path.name + ".da-buttare")
        shutil.rmtree(via, ignore_errors=True)
        os.replace(parte, via)
        _fsync(path.parent)
        shutil.rmtree(via, ignore_errors=True)


# ============================================================================= store


class SQLiteMemoryStore:
    """``MemoryStore`` legato a un solo scope e a un solo file."""

    def __init__(self, *_a, **_k):  # pragma: no cover - si apre solo con open()
        raise TypeError("usa SQLiteMemoryStore.open(directory, scope)")

    # ----------------------------------------------------------------- apertura

    @classmethod
    def path_for(cls, directory: str | os.PathLike, scope: Scope) -> pathlib.Path:
        return pathlib.Path(directory) / f"{scope.file_stem}.db"

    @classmethod
    def journal_path_for(cls, directory: str | os.PathLike, scope: Scope) -> pathlib.Path:
        return pathlib.Path(directory) / f"{scope.file_stem}.erasure.jsonl"

    @classmethod
    def open(
        cls,
        directory: str | os.PathLike,
        scope: Scope,
        *,
        create: bool = False,
        clock: Clock = SYSTEM_CLOCK,
        policy: Policy = DEFAULT_POLICY,
    ) -> "SQLiteMemoryStore":
        if not isinstance(scope, Scope):
            raise ScopeViolation("serve uno Scope validato")
        path = cls.path_for(directory, scope)
        with _blocco_ripristino(path):          # un ripristino in corso o rimasto a meta'
            _annulla_ripristino_interrotto(path)
        return cls._apri(directory, scope, create, clock, policy)

    @classmethod
    def _apri(cls, directory, scope, create, clock, policy) -> "SQLiteMemoryStore":
        path = cls.path_for(directory, scope)
        is_new = not path.exists()
        if is_new and not create:
            raise FileNotFoundError(f"archivio inesistente: {path}")
        self = object.__new__(cls)
        self.scope = scope
        self.path = path
        self.journal_path = cls.journal_path_for(directory, scope)
        self._clock = clock
        self._policy = policy
        self._maintenance = True
        self._pending: dict[str, ErasureSelector] = {}
        self._insieme = self._insieme_rotto = False
        self._conn = sqlite3.connect(str(path), isolation_level=None)
        try:
            self._conn.set_authorizer(self._authorize)
            self._setup(is_new)
            self._ensure_turns_fts()        # prima del reapply: la pulizia fisica lo rigenera
            if not self._reapply_journal():
                pending = self._conn.execute(
                    "SELECT value FROM meta WHERE key = 'cleanup_pending'").fetchone()
                if pending and pending[0] == "1":
                    self._physical_cleanup()
        except BaseException:
            self._conn.close()
            raise
        self._maintenance = False
        return self

    def _setup(self, is_new: bool) -> None:
        c = self._conn
        c.execute("PRAGMA foreign_keys = ON")
        c.execute("PRAGMA secure_delete = ON")
        c.execute("PRAGMA journal_mode = WAL")
        c.execute("PRAGMA synchronous = FULL")
        c.execute("PRAGMA trusted_schema = OFF")
        if is_new:
            with self._tx():
                for stmt in _ddl(self.scope) + _ddl_v2(self.scope):
                    c.execute(stmt)
                c.executemany("INSERT INTO meta(key, value) VALUES (?, ?)", [
                    ("instance_scope", self.scope.value),
                    ("schema_version", SCHEMA_VERSION),
                    ("origin", ORIGIN),
                ])
            return
        try:
            row = c.execute("SELECT value FROM meta WHERE key = 'instance_scope'").fetchone()
        except sqlite3.DatabaseError as exc:
            raise ScopeViolation(f"file senza meta.instance_scope: {self.path}") from exc
        if row is None or row[0] != self.scope.value:
            found = row[0] if row else None
            raise ScopeViolation(
                f"il file {self.path.name} appartiene allo scope {found!r}, non a {self.scope.value!r}")
        ver = c.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        if ver is not None and ver[0] in SUPPORTED_UPGRADES:
            self._upgrade(ver[0])
            ver = (SCHEMA_VERSION,)
        if ver is None or ver[0] != SCHEMA_VERSION:
            raise StoreError(f"versione di schema non supportata: {ver!r}")

    def _upgrade(self, current: str) -> None:
        """Migrazione in una transazione: o tutto lo schema nuovo, o niente."""
        if current == "1":
            with self._tx() as c:
                for stmt in _ddl_v2(self.scope):
                    c.execute(stmt)
                c.execute("UPDATE meta SET value = '2' WHERE key = 'schema_version'")

    def close(self) -> None:
        self._conn.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # --------------------------------------------------------------- authorizer

    def _authorize(self, action, arg1, arg2, dbname, source):
        """Difesa 5 (§5). Durante l'apertura e la manutenzione lo store usa i suoi PRAGMA."""
        if action in (sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH):
            return sqlite3.SQLITE_DENY
        if self._maintenance:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_PRAGMA:
            if arg1 in READ_PRAGMAS and arg2 is None:
                return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_DENY
        if action in (sqlite3.SQLITE_READ, sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE,
                      sqlite3.SQLITE_DELETE):
            if dbname not in (None, "main") or arg1 not in KNOWN_TABLES:
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK
        if action in _DDL_ACTIONS:
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    @contextlib.contextmanager
    def _maintenance_mode(self) -> Iterator[None]:
        prev, self._maintenance = self._maintenance, True
        try:
            yield
        finally:
            self._maintenance = prev

    # ------------------------------------------------------------- transazioni

    @contextlib.contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        """``BEGIN IMMEDIATE … COMMIT``: un errore annulla tutto, indice FTS compreso (§4.3)."""
        if self._insieme:                       # dentro ``insieme()``: decide la transazione esterna
            try:
                yield self._conn
            except BaseException:
                self._insieme_rotto = True      # anche se chi chiama ignora l'errore, non si conferma
                raise
            return
        if self._conn.in_transaction:
            raise StoreError("transazione annidata")
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield self._conn
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        else:
            self._conn.execute("COMMIT")

    @contextlib.contextmanager
    def insieme(self, *, scope: Scope) -> Iterator[None]:
        """Piu' operazioni in una transazione sola: o tutte o nessuna.

        Se una fallisce si annulla tutto, anche quando chi chiama intercetta l'errore. Cancellazioni,
        copie e manutenzione qui dentro sono vietate: toccano file che un ROLLBACK non riporta indietro."""
        self._check(scope)
        if self._insieme:
            raise StoreError("transazione annidata")
        with self._tx():
            self._insieme, self._insieme_rotto = True, False
            try:
                yield
                if self._insieme_rotto:
                    raise StoreError("un'operazione dell'insieme e' fallita: annullate tutte")
            finally:
                self._insieme = False

    def _da_sola(self) -> None:
        if self._insieme or self._conn.in_transaction:
            raise StoreError("operazione non ammessa dentro una transazione")

    def _check(self, scope: Scope) -> str:
        """Difesa 6: lo scope passato deve coincidere con quello dell'istanza, prima di tutto."""
        require_same_scope(self.scope, scope)
        return self.scope.value

    # ===================================================================== turni

    def append_turn(self, turn: Turn, *, scope: Scope) -> str:
        s = self._check(scope)
        if turn.scope != scope:
            raise ScopeViolation("il turno dichiara uno scope diverso")
        ref = turn.ref or f"t_{self._clock.uuid4().hex}"
        created = turn.observed_at or self._clock.time()
        with self._tx() as c:
            c.execute(
                "INSERT INTO turns(turn_ref, scope, session_id, actor, role, raw_text, trusted,"
                " created_at) VALUES (?,?,?,?,?,?,?,?)"
                " ON CONFLICT(turn_ref, scope) DO NOTHING",   # idempotente, verbatim immutabile
                (ref, s, turn.conversation_id or None, turn.actor, turn.role, turn.raw_text,
                 int(bool(turn.trusted)), float(created)))
        return ref

    def turn(self, turn_ref: str, *, scope: Scope) -> Turn | None:
        s = self._check(scope)
        row = self._conn.execute(
            "SELECT turn_ref, role, actor, raw_text, created_at, trusted, session_id"
            " FROM turns WHERE turn_ref = ? AND scope = ?", (turn_ref, s)).fetchone()
        if row is None:
            return None
        return Turn(ref=row[0], scope=self.scope, role=row[1], actor=row[2], raw_text=row[3],
                    observed_at=row[4], trusted=bool(row[5]), conversation_id=row[6] or "")

    def recent_turns(self, *, scope: Scope, actor: str | None = None,
                     session_id: str | None = None, within_s: float | None = None,
                     limit: int = 12, now: float | None = None) -> list[Turn]:
        """Turni recenti in ordine cronologico (sola lettura), per la capsule di continuità.

        Filtri opzionali: ``actor`` (chi ha parlato), ``session_id`` (un filo), ``within_s``
        (finestra temporale dal momento ``now``). Nessuna sintesi: solo righe verbatim.
        """
        s = self._check(scope)
        # scope = ? è letterale (difesa #7); i filtri opzionali sono frammenti fissi,
        # i valori sempre parametrizzati (nessuna interpolazione di dati).
        sql = ("SELECT turn_ref, role, actor, raw_text, created_at, trusted, session_id"
               " FROM turns WHERE scope = ?")
        args: list = [s]
        if actor is not None:
            sql += " AND actor = ?"; args.append(actor)
        if session_id is not None:
            sql += " AND session_id = ?"; args.append(session_id)
        if within_s is not None:
            t0 = (now if now is not None else self._clock.time()) - float(within_s)
            sql += " AND created_at >= ?"; args.append(float(t0))
        sql += " ORDER BY created_at DESC, turn_ref DESC LIMIT ?"
        rows = self._conn.execute(sql, (*args, int(limit))).fetchall()
        rows.reverse()                        # cronologico
        return [Turn(ref=r[0], scope=self.scope, role=r[1], actor=r[2], raw_text=r[3],
                     observed_at=r[4], trusted=bool(r[5]), conversation_id=r[6] or "")
                for r in rows]

    def _ensure_turns_fts(self) -> None:
        """Indice FTS5 sui turni (M2, canale verbatim). Migrazione idempotente e additiva:
        crea la tabella virtuale + i trigger di sincronia se mancano e ribalta i turni esistenti.
        Esterna a 'turns' (content='turns'): il verbatim non si duplica. La redazione (erasure)
        aggiorna l'indice, così il contenuto cancellato non è più ricercabile."""
        if self._conn.execute("SELECT 1 FROM sqlite_master WHERE type='table'"
                              " AND name='turns_fts'").fetchone():
            return
        with self._maintenance_mode(), self._tx() as c:
            c.execute("CREATE VIRTUAL TABLE turns_fts USING fts5("
                      "raw_text, scope UNINDEXED, content='turns', content_rowid='rowid',"
                      " tokenize='unicode61 remove_diacritics 2')")
            c.execute("CREATE TRIGGER turns_fts_ai AFTER INSERT ON turns BEGIN"
                      " INSERT INTO turns_fts(rowid, raw_text, scope)"
                      " VALUES (new.rowid, new.raw_text, new.scope); END")
            c.execute("CREATE TRIGGER turns_fts_au AFTER UPDATE OF raw_text ON turns BEGIN"
                      " INSERT INTO turns_fts(turns_fts, rowid, raw_text, scope)"
                      " VALUES ('delete', old.rowid, old.raw_text, old.scope);"
                      " INSERT INTO turns_fts(rowid, raw_text, scope)"
                      " VALUES (new.rowid, new.raw_text, new.scope); END")
            # backfill dei turni già presenti (le righe redatte entrano come '[rimosso]')
            c.execute("INSERT INTO turns_fts(rowid, raw_text, scope)"
                      " SELECT rowid, raw_text, scope FROM turns")

    def search_turns(self, query: str, *, scope: Scope, actor: str | None = None,
                     within_s: float | None = None, now: float | None = None,
                     limit: int = 12) -> list[Turn]:
        """Canale verbatim (M2): turni rilevanti via FTS5, in ordine di pertinenza (bm25).

        Isolamento per attore a livello applicativo: con ``actor`` dato tornano solo i suoi
        turni e quelli condivisi (``actor IS NULL``). I turni redatti (erasure) sono esclusi:
        il loro contenuto non è ricercabile. Sola lettura, nessun ``touch``/rinnovo TTL."""
        s = self._check(scope)
        q = _fts_query(query)
        if q is None:
            return []
        n = max(1, min(int(limit), _MAX_LIMIT))
        sql = ("SELECT t.turn_ref, t.role, t.actor, t.raw_text, t.created_at, t.trusted,"
               " t.session_id FROM turns_fts f"
               " JOIN turns t ON t.rowid = f.rowid AND t.scope = :scope"
               " WHERE turns_fts MATCH :q AND f.scope = :scope AND t.redacted_at IS NULL")
        params: dict = {"scope": s, "q": q, "n": n}
        if actor is not None:
            sql += " AND (t.actor = :actor OR t.actor IS NULL)"
            params["actor"] = actor
        if within_s is not None:
            params["t0"] = (now if now is not None else self._clock.time()) - float(within_s)
            sql += " AND t.created_at >= :t0"
        sql += " ORDER BY bm25(turns_fts), t.created_at LIMIT :n"
        rows = self._conn.execute(sql, params).fetchall()
        return [Turn(ref=r[0], scope=self.scope, role=r[1], actor=r[2], raw_text=r[3],
                     observed_at=r[4], trusted=bool(r[5]), conversation_id=r[6] or "")
                for r in rows]

    def recall_memories(self, query: str, *, scope: Scope, actor: str | None = None,
                        now: float | None = None, limit: int = 8,
                        include_passive: bool = False) -> list[MemoryRecord]:
        """Canale semantico/base (M2): fatti rilevanti via FTS5 con validità temporale e
        isolamento per attore. Esclude: non attivi (superseduti/scaduti/in quarantena/cancellati),
        scaduti per ``expires_at`` non ancora spazzati, e — salvo richiesta — le note ``passive``
        (come l'originale: la base non include il passive). Sola lettura, nessun ``touch``."""
        s = self._check(scope)
        q = _fts_query(query)
        if q is None:
            return []
        n = max(1, min(int(limit), _MAX_LIMIT))
        t_now = now if now is not None else self._clock.time()
        cols = ", ".join(f"m.{c}" for c in _MEM_COLS.split(", "))
        sql = (f"SELECT {cols} FROM memories_fts f"
               " JOIN memories m ON m.rowid = f.rowid AND m.scope = :scope"
               " WHERE memories_fts MATCH :q AND f.scope = :scope AND m.status = 'active'"
               " AND (m.expires_at IS NULL OR m.expires_at > :now)")
        params: dict = {"scope": s, "q": q, "n": n, "now": float(t_now)}
        if actor is not None:                       # personale dell'attore + condiviso (NULL)
            sql += " AND (m.actor = :actor OR m.actor IS NULL)"
            params["actor"] = actor
        if not include_passive:                     # la base esclude il passive (§6)
            sql += " AND m.source <> 'passive'"
        sql += " ORDER BY bm25(memories_fts), m.created_at LIMIT :n"
        rows = self._conn.execute(sql, params).fetchall()
        return [self._to_record(r) for r in rows]

    def memorie_di(self, actor: str, *, scope: Scope) -> list[MemoryRecord]:
        """Tutte le memorie di una persona, anche sostituite o in quarantena (mai quelle cancellate)."""
        s = self._check(scope)
        rows = self._conn.execute(
            f"SELECT {_MEM_COLS} FROM memories WHERE scope = ? AND actor = ? AND status <> 'erased'"
            " ORDER BY created_at, rowid", (s, actor)).fetchall()
        return [self._to_record(r) for r in rows]

    # ================================================================ provenienza

    def register_source(self, node: LineageNode, *, scope: Scope) -> None:
        """Registra una sorgente in ``source_lineage`` (sensore, lettura, statistica derivata).

        Le righe sono immutabili e il genitore deve esistere prima del figlio: cosi' la
        catena non puo' contenere cicli. Una registrazione identica e' una no-op.
        """
        s = self._check(scope)
        sid = node.source_id
        if ":" not in sid or sid.startswith(RESERVED_PREFIXES):
            raise ValueError(f"source_id non registrabile: {sid!r}")
        with self._tx() as c:
            row = c.execute(
                "SELECT parent_id, is_primary, is_estimate FROM source_lineage"
                " WHERE source_id = ? AND scope = ?", (sid, s)).fetchone()
            wanted = (node.parent_id, int(node.is_primary), int(node.is_estimate))
            if row is not None:
                if tuple(row) != wanted:
                    raise ValueError(f"sorgente gia' registrata con altri attributi: {sid}")
                return
            c.execute("INSERT INTO source_lineage(source_id, scope, parent_id, is_primary,"
                      " is_estimate) VALUES (?,?,?,?,?)", (sid, s, *wanted))

    def _lineage(self) -> dict[str, LineageNode]:
        s = self.scope.value
        out = {r[0]: LineageNode(r[0], r[1], bool(r[2]), bool(r[3])) for r in self._conn.execute(
            "SELECT source_id, parent_id, is_primary, is_estimate FROM source_lineage"
            " WHERE scope = ?", (s,))}
        # Il turno verbatim e' un'origine primaria (§3.4): parola di una persona.
        for (ref,) in self._conn.execute(
                "SELECT turn_ref FROM turns WHERE scope = ? AND redacted_at IS NULL", (s,)):
            out[f"turn:{ref}"] = LineageNode(f"turn:{ref}", None, True, False)
        return out

    def _edges(self) -> dict[str, list[str]]:
        """Grafo memoria -> memorie da cui dipende (derivazione + evidenze di tipo memoria)."""
        s = self.scope.value
        edges: dict[str, list[str]] = {}
        for mid, pid in self._conn.execute(
                "SELECT memory_id, parent_id FROM memory_derivation WHERE scope = ?", (s,)):
            edges.setdefault(mid, []).append(pid)
        for mid, pid in self._conn.execute(
                "SELECT memory_id, ref_memory_id FROM evidence"
                " WHERE scope = ? AND kind = 'memory'", (s,)):
            edges.setdefault(mid, []).append(pid)
        return edges

    # ================================================================== evidenze

    def _validate_evidence(self, memory_id: str, ev: Evidence) -> dict[str, Any]:
        """Verifica deterministica (§3.4). Restituisce le colonne da scrivere o rifiuta."""
        s = self.scope.value
        kind, sid = ev.kind, ev.source_id
        prefix, _, ident = sid.partition(":")
        cols: dict[str, Any] = {"turn_ref": None, "ref_memory_id": None, "actor": None,
                                "quote": None, "value": ev.value}
        if kind in ("turn", "user_confirmation"):
            if prefix != "turn":
                raise EvidenceRejected(f"{kind}: source_id deve essere 'turn:<ref>'")
            row = self._conn.execute(
                "SELECT role, actor, raw_text, redacted_at FROM turns"
                " WHERE turn_ref = ? AND scope = ?", (ident, s)).fetchone()
            if row is None or row[3] is not None:
                raise EvidenceRejected(f"turno inesistente in questo scope: {ident}")
            role, actor, text, _ = row
            if ev.actor is not None and ev.actor != actor:
                raise EvidenceRejected("l'attore dichiarato non coincide con quello del turno")
            if kind == "turn":
                if not validate_turn_evidence(ev, text):
                    raise EvidenceRejected("la citazione non sta nel testo verbatim del turno")
                cols["quote"] = ev.quote
            elif role != "user":
                raise EvidenceRejected("una conferma deve venire da un turno dell'utente")
            cols.update(turn_ref=ident, actor=actor, origin_id=sid)
            return cols
        if kind == "memory":
            if prefix != "memory" or ident == memory_id:
                raise EvidenceRejected("evidenza di memoria non valida o autoreferenziale")
            row = self._conn.execute("SELECT status FROM memories WHERE id = ? AND scope = ?",
                                     (ident, s)).fetchone()
            if row is None or row[0] == "erased":
                raise EvidenceRejected(f"memoria inesistente in questo scope: {ident}")
            edges = self._edges()
            edges.setdefault(memory_id, []).append(ident)
            try:
                check_acyclic(edges)
            except LineageError as exc:
                raise EvidenceRejected(str(exc)) from exc
            cols.update(ref_memory_id=ident, origin_id=sid)
            return cols
        # ha_event, statistic, meter_reading: la sorgente deve essere registrata.
        if sid.startswith(RESERVED_PREFIXES):
            raise EvidenceRejected(f"{kind}: prefisso riservato in {sid!r}")
        try:
            origin = resolve_origin(sid, self._lineage())
        except LineageError as exc:
            raise EvidenceRejected(str(exc)) from exc
        cols.update(origin_id=origin.source_id)
        return cols

    def _insert_evidence(self, memory_id: str, ev: Evidence, relation: str) -> bool:
        if relation not in RELATIONS:
            raise ValueError(f"relazione non ammessa: {relation!r}")
        s = self.scope.value
        if self._conn.execute("SELECT 1 FROM evidence WHERE memory_id = ? AND ref = ? AND scope = ?",
                              (memory_id, ev.source_id, s)).fetchone():
            return False                         # stessa sorgente due volte: non conta di piu'
        cols = self._validate_evidence(memory_id, ev)
        self._conn.execute(
            "INSERT INTO evidence(id, memory_id, scope, kind, ref, origin_id, actor, quote, value,"
            " relation, observed_at, validated_at, turn_ref, ref_memory_id)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (f"e_{self._clock.uuid4().hex}", memory_id, s, ev.kind, ev.source_id,
             cols["origin_id"], cols["actor"], cols["quote"], cols["value"], relation,
             float(ev.observed_at), self._clock.time(), cols["turn_ref"], cols["ref_memory_id"]))
        return True

    def add_evidence(self, memory_id: str, ev: Evidence, *, scope: Scope,
                     relation: str = "supports") -> None:
        s = self._check(scope)
        with self._tx() as c:
            row = c.execute("SELECT status FROM memories WHERE id = ? AND scope = ?",
                            (memory_id, s)).fetchone()
            if row is None or row[0] == "erased":
                raise LookupError(f"memoria inesistente in questo scope: {memory_id}")
            inserted = self._insert_evidence(memory_id, ev, relation)
            if inserted and relation == "contradicts":
                self._downgrade_if_contradicted(memory_id, ev)

    def _downgrade_if_contradicted(self, memory_id: str, ev: Evidence) -> bool:
        """Anche chi e' attendibile puo' sbagliare (17/12/2026): una contraddizione da
        un'origine primaria valida (non stima, non modello) riporta un ricordo ``asserted``
        a ``probable`` da verificare, qualunque fosse la sua fonte."""
        s = self.scope.value
        row = self._conn.execute("SELECT modality FROM memories WHERE id = ? AND scope = ?",
                                 (memory_id, s)).fetchone()
        if row is None or row[0] != "asserted":
            return False
        check = promotion_decision(memory_id, (ev,), self._evidence_context())
        if not check.counted_origins:
            return False
        self._conn.execute("UPDATE memories SET modality = 'probable', requires_verification = 1,"
                           " asserted_at = NULL WHERE id = ? AND scope = ?", (memory_id, s))
        return True

    def _evidence_of(self, memory_id: str) -> tuple[Evidence, ...]:
        rows = self._conn.execute(
            "SELECT kind, ref, actor, quote, value, observed_at FROM evidence"
            " WHERE memory_id = ? AND scope = ? AND relation <> 'contradicts' ORDER BY rowid",
            (memory_id, self.scope.value)).fetchall()
        return tuple(Evidence(r[0], r[1], r[2], r[3], r[4], r[5]) for r in rows)

    def _evidence_context(self) -> EvidenceContext:
        s = self.scope.value
        derived: dict[str, list[str]] = {}
        for mid, pid in self._conn.execute(
                "SELECT memory_id, parent_id FROM memory_derivation WHERE scope = ?", (s,)):
            derived.setdefault(mid, []).append(pid)
        sources = dict(self._conn.execute(
            "SELECT id, source FROM memories WHERE scope = ? AND status <> 'erased'", (s,)))
        mem_ev = {mid: self._evidence_of(mid) for mid in sources}
        return EvidenceContext(lineage=self._lineage(), derived_from=derived,
                               memory_sources=sources, memory_evidence=mem_ev)

    def promote(self, memory_id: str, *, scope: Scope) -> PromotionDecision:
        """Da ``probable`` ad ``asserted`` solo se le regole di §3.4 lo consentono."""
        s = self._check(scope)
        with self._tx() as c:
            row = c.execute("SELECT modality, status FROM memories WHERE id = ? AND scope = ?",
                            (memory_id, s)).fetchone()
            if row is None or row[1] != "active":
                raise LookupError(f"memoria attiva inesistente in questo scope: {memory_id}")
            decision = promotion_decision(memory_id, self._evidence_of(memory_id),
                                          self._evidence_context())
            if decision.promote and row[0] != "asserted":
                c.execute("UPDATE memories SET modality = 'asserted', asserted_at = ?,"
                          " requires_verification = 0 WHERE id = ? AND scope = ?",
                          (self._clock.time(), memory_id, s))
            return decision

    # ================================================================== memorie

    def save(self, record: MemoryRecord, *, scope: Scope) -> str | None:
        """Salva una memoria con le sue evidenze e derivazioni, in una sola transazione.

        Restituisce ``None`` (come Euri) se il guard rifiuta il contenuto o se esiste gia'
        una memoria attiva con la stessa fonte e lo stesso testo normalizzato.
        """
        s = self._check(scope)
        if record.scope != scope:
            raise ScopeViolation("il record dichiara uno scope diverso da quello passato")
        prov = record.provenance
        if record.modality not in FACT_MODALITIES or record.durability not in FACT_DURABILITY:
            raise ValueError("modalita' o durata non ammesse")
        if record.status != "active":
            raise ValueError("si salvano solo memorie attive")
        if not (record.content or "").strip():
            return None
        if record.modality == "asserted":
            rank = self._policy.source_risk_rank.get(prov.source, self._policy.source_risk_default)
            if prov.source in MODEL_OUTPUT_SOURCES or rank != 0:
                raise ValueError(
                    f"fonte {prov.source!r}: si salva come 'probable' e si promuove con promote()")
        verdict = guard.evaluate(record.content, prov.source, policy=self._policy)
        if verdict["reject"]:
            return None
        flags = dict(record.flags)
        safety = sorted(set(flags.pop("safety_flag", [])) | set(verdict["safety_flag"]))
        mid = record.id or f"m_{self._clock.uuid4().hex}"
        created = record.created_at or self._clock.time()
        chash = _normalized_hash(record.content)
        with self._tx() as c:
            if prov.source == "conversation" and prov.actor:
                # lo stesso ricordo di due persone sono due ricordi: l'impronta comprende di chi e'
                dup = c.execute("SELECT id FROM memories WHERE scope = ? AND source = ? AND actor = ? AND"
                                " content_hash IN (?, ?) AND status = 'active'",
                                (s, prov.source, prov.actor, chash,       # chash: ricordi di prima
                                 _impronta_personale(prov.actor, record.content))).fetchone()
                chash = _impronta_personale(prov.actor, record.content)
            else:
                dup = c.execute("SELECT id FROM memories WHERE scope = ? AND source = ? AND"
                                " content_hash = ? AND status = 'active'",
                                (s, prov.source, chash)).fetchone()
            if dup is not None:
                return None
            c.execute(
                "INSERT INTO memories(id, scope, content, content_hash, category, memory_kind,"
                " domain, knowledge_class, modality, durability, source, actor, turn_ref,"
                " ha_context_id, requires_verification, consolidation_risk, safety_flag, status,"
                " created_at, asserted_at, event_start, event_end, expires_at, axes,"
                " temporal_context, context_meta)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'active',?,?,?,?,?,?,?,?)",
                (mid, s, record.content, chash, flags.pop("category", None),
                 flags.pop("memory_kind", None), flags.pop("domain", None),
                 record.knowledge_class, record.modality, record.durability, prov.source,
                 prov.actor, prov.turn_ref, prov.ha_context_id, int(record.requires_verification),
                 flags.pop("consolidation_risk", "ok"), json.dumps(safety), float(created),
                 float(created) if record.modality == "asserted" else None,
                 flags.pop("event_start", None), flags.pop("event_end", None), record.expires_at,
                 _json_or_none(flags.pop("axes", None)),
                 _json_or_none(flags.pop("temporal_context", None)),
                 _json_or_none(flags or None)))
            for parent in dict.fromkeys(prov.derived_from):
                c.execute("INSERT INTO memory_derivation(memory_id, parent_id, scope)"
                          " VALUES (?,?,?)", (mid, parent, s))
            if prov.derived_from:
                try:
                    check_acyclic(self._edges())
                except LineageError as exc:
                    raise EvidenceRejected(str(exc)) from exc
            for ev in record.evidence:
                self._insert_evidence(mid, ev, "new" if ev.kind == "turn" else "supports")
        return mid

    def get(self, memory_id: str, *, scope: Scope) -> MemoryRecord | None:
        s = self._check(scope)
        row = self._conn.execute(f"SELECT {_MEM_COLS} FROM memories WHERE id = ? AND scope = ?",
                                 (memory_id, s)).fetchone()
        return self._to_record(row) if row else None

    def search(self, query: str, *, scope: Scope, limit: int) -> list[MemoryRecord]:
        """Ricerca FTS con join esplicito su rowid *e* scope, mai FTS da solo (§4.4)."""
        s = self._check(scope)
        q = _fts_query(query)
        if q is None:
            return []
        n = max(1, min(int(limit), _MAX_LIMIT))
        cols = ", ".join(f"m.{c}" for c in _MEM_COLS.split(", "))
        rows = self._conn.execute(
            f"SELECT {cols} FROM memories_fts f"
            " JOIN memories m ON m.rowid = f.rowid AND m.scope = :scope"
            " WHERE memories_fts MATCH :q AND f.scope = :scope AND m.status = 'active'"
            " ORDER BY bm25(memories_fts), m.created_at LIMIT :n",
            {"scope": s, "q": q, "n": n}).fetchall()
        return [self._to_record(r) for r in rows]

    def by_timerange(self, start: float, end: float, *, scope: Scope) -> list[MemoryRecord]:
        s = self._check(scope)
        rows = self._conn.execute(
            f"SELECT {_MEM_COLS} FROM memories WHERE scope = ? AND status = 'active'"
            " AND created_at >= ? AND created_at < ? ORDER BY created_at, id",
            (s, float(start), float(end))).fetchall()
        return [self._to_record(r) for r in rows]

    def supersede(self, old_id: str, new_id: str, *, scope: Scope) -> bool:
        s = self._check(scope)
        if old_id == new_id:
            return False
        with self._tx() as c:
            found = c.execute("SELECT count(*) FROM memories WHERE scope = ? AND"
                              " status = 'active' AND id IN (?, ?)", (s, old_id, new_id)).fetchone()
            if found[0] != 2:
                return False
            c.execute("UPDATE memories SET status = 'superseded', superseded_by = ?"
                      " WHERE id = ? AND scope = ?", (new_id, old_id, s))
        return True

    def quarantine(self, ids: list[str], reason: str, *, scope: Scope) -> None:
        s = self._check(scope)
        tag = "quarantine:" + re.sub(r"[^a-z0-9_]+", "_", (reason or "").lower()).strip("_")[:40]
        with self._tx() as c:
            for mid in dict.fromkeys(ids):
                row = c.execute("SELECT safety_flag FROM memories WHERE id = ? AND scope = ?"
                                " AND status = 'active'", (mid, s)).fetchone()
                if row is None:
                    continue
                flags = sorted(set(json.loads(row[0])) | {tag})
                c.execute("UPDATE memories SET status = 'quarantined', safety_flag = ?"
                          " WHERE id = ? AND scope = ?", (json.dumps(flags), mid, s))

    def expire_due(self, *, scope: Scope) -> int:
        """Job di pulizia dei TTL (§4.1): le memorie scadute passano a ``expired``."""
        s = self._check(scope)
        with self._tx() as c:
            cur = c.execute("UPDATE memories SET status = 'expired' WHERE scope = ? AND"
                            " status = 'active' AND expires_at IS NOT NULL AND expires_at <= ?",
                            (s, self._clock.time()))
            return cur.rowcount

    def _to_record(self, row) -> MemoryRecord:
        d = dict(zip(_MEM_COLS.split(", "), row))
        derived = tuple(r[0] for r in self._conn.execute(
            "SELECT parent_id FROM memory_derivation WHERE memory_id = ? AND scope = ?"
            " ORDER BY rowid", (d["id"], self.scope.value)))
        flags: dict[str, Any] = json.loads(d["context_meta"]) if d["context_meta"] else {}
        for key in ("category", "memory_kind", "domain", "event_start", "event_end"):
            if d[key] is not None:
                flags[key] = d[key]
        for key in ("axes", "temporal_context"):
            if d[key]:
                flags[key] = json.loads(d[key])
        if d["consolidation_risk"] != "ok":
            flags["consolidation_risk"] = d["consolidation_risk"]
        safety = json.loads(d["safety_flag"])
        if safety:
            flags["safety_flag"] = safety
        if d["superseded_by"]:
            flags["superseded_by"] = d["superseded_by"]
        return MemoryRecord(
            id=d["id"], scope=self.scope, content=d["content"],
            provenance=Provenance(d["source"], d["actor"], d["turn_ref"], d["ha_context_id"],
                                  derived),
            modality=d["modality"], durability=d["durability"],
            knowledge_class=d["knowledge_class"], status=d["status"], created_at=d["created_at"],
            requires_verification=bool(d["requires_verification"]), expires_at=d["expires_at"],
            evidence=self._evidence_of(d["id"]), flags=flags)

    # ============================================================ cancellazione

    def _erasure_snapshot(self) -> tuple[dict[str, TurnView], dict[str, MemoryView]]:
        s = self.scope.value
        turns = {r[0]: TurnView(r[0], r[1], r[2], r[3]) for r in self._conn.execute(
            "SELECT turn_ref, actor, raw_text, created_at FROM turns"
            " WHERE scope = ? AND redacted_at IS NULL", (s,))}
        derived: dict[str, list[str]] = {}
        for mid, pid in self._conn.execute(
                "SELECT memory_id, parent_id FROM memory_derivation WHERE scope = ?", (s,)):
            derived.setdefault(mid, []).append(pid)
        memories: dict[str, MemoryView] = {}
        for mid, content, modality, source, actor, turn_ref, created in self._conn.execute(
                "SELECT id, content, modality, source, actor, turn_ref, created_at FROM memories"
                " WHERE scope = ? AND status <> 'erased'", (s,)).fetchall():
            ev = list(self._evidence_of(mid))
            # La memoria nata da un turno lo cita anche senza riga di evidenza (§4.5 passo 2).
            if turn_ref and turn_ref in turns and all(e.source_id != f"turn:{turn_ref}" for e in ev):
                ev.append(Evidence("turn", f"turn:{turn_ref}", actor=turns[turn_ref].actor))
            memories[mid] = MemoryView(mid, content, modality, tuple(ev),
                                       tuple(derived.get(mid, ())), source, created)
        return turns, memories

    def _compute_plan(self, selector: ErasureSelector) -> ErasurePlan:
        turns, memories = self._erasure_snapshot()
        return core_plan_erasure(self.scope.value, selector, turns, memories, self._lineage())

    def plan_erasure(self, selector: ErasureSelector, *, scope: Scope) -> ErasurePlan:
        """Passo 2: il piano, senza modificare nulla. Va riletto all'utente (``summary_it``)."""
        self._check(scope)
        plan = self._compute_plan(selector)
        self._pending[plan.plan_hash] = selector
        return plan

    def execute_erasure(self, plan: ErasurePlan, authorization_id: str, *,
                        scope: Scope) -> dict:
        """Passi 4-5: una transazione, poi pulizia fisica. Restituisce la riga di log.

        L'autorizzazione e' monouso (UNIQUE in ``erasure_log``). Le autorizzazioni complete
        con scadenza e destinatario (§6.3) arrivano con l'Action Controller in F5.
        """
        s = self._check(scope)
        self._da_sola()                          # il giornale su disco non si annulla con un ROLLBACK
        if plan.scope != s or not verify_plan_hash(plan):
            raise ErasureRefused("piano alterato o di un altro scope")
        selector = self._pending.get(plan.plan_hash)
        if selector is None:
            raise ErasureRefused("piano non emesso da questo archivio o gia' eseguito")
        if not isinstance(authorization_id, str) or len(authorization_id) < 16:
            raise ErasureRefused("autorizzazione mancante o troppo corta")
        with self._tx() as c:
            if c.execute("SELECT 1 FROM erasure_log WHERE authorization_id = ? AND scope = ?",
                         (authorization_id, s)).fetchone():
                raise ErasureRefused("autorizzazione gia' usata")
            if self._compute_plan(selector).plan_hash != plan.plan_hash:
                raise ErasureRefused("i dati sono cambiati dopo la conferma: ripianificare")
            entry = erasure_log_entry(plan, authorization_id=authorization_id,
                                      executed_at=self._clock.time())
            self._apply_erasure(entry, plan.evidence_to_delete, reapplied=False)
            self._journal_append(entry)          # prima del COMMIT: vedi F2_REPORT
        self._pending.pop(plan.plan_hash, None)
        return {**entry, "physical_cleanup": self._physical_cleanup()}

    def _apply_erasure(self, entry: dict, evidence_pairs: Iterable[tuple[str, str]], *,
                       reapplied: bool) -> None:
        """Applica una cancellazione dentro la transazione corrente."""
        c, s = self._conn, self.scope.value
        eid, now = entry["plan_hash"], self._clock.time()
        turns = list(entry["turn_refs"])
        erase = list(entry["erased_memory_ids"])
        downgrade = list(entry["downgraded_memory_ids"])
        c.execute("INSERT INTO erasure_log(id, scope, authorization_id, executed_at, state,"
                  " counts, reapplied) VALUES (?,?,?,?,'in_progress',?,?)",
                  (eid, s, entry["authorization_id"], float(entry["executed_at"]),
                   json.dumps(entry["counts"], sort_keys=True), int(reapplied)))
        c.executemany("INSERT INTO erasure_log_items(erasure_id, scope, item_kind, item_id)"
                      " VALUES (?,?,?,?)",
                      [(eid, s, "turn", r) for r in turns]
                      + [(eid, s, "memory_erase", m) for m in erase]
                      + [(eid, s, "memory_downgrade", m) for m in downgrade])
        for (mid, ref) in evidence_pairs:
            c.execute("DELETE FROM evidence WHERE memory_id = ? AND ref = ? AND scope = ?",
                      (mid, ref, s))
        for ref in turns:
            c.execute("DELETE FROM evidence WHERE turn_ref = ? AND scope = ?", (ref, s))
            c.execute("UPDATE turns SET raw_text = ?, redacted_at = ?, actor = NULL,"
                      " session_id = NULL WHERE turn_ref = ? AND scope = ? AND redacted_at IS NULL",
                      (REDACTED, now, ref, s))
        for mid in erase:
            c.execute("DELETE FROM evidence WHERE (memory_id = ? OR ref_memory_id = ?)"
                      " AND scope = ?", (mid, mid, s))
            c.execute("UPDATE memories SET content = '', content_hash = 'erased:' || id,"
                      " category = NULL, memory_kind = NULL, domain = NULL, actor = NULL,"
                      " ha_context_id = NULL, axes = NULL, temporal_context = NULL,"
                      " context_meta = NULL, safety_flag = '[]', status = 'erased'"
                      " WHERE id = ? AND scope = ? AND status <> 'erased'", (mid, s))
        for mid in downgrade:
            c.execute("UPDATE memories SET modality = 'probable', requires_verification = 1,"
                      " asserted_at = NULL WHERE id = ? AND scope = ? AND status <> 'erased'"
                      " AND modality = 'asserted'", (mid, s))
        c.execute("UPDATE erasure_log SET state = 'done' WHERE id = ? AND scope = ?", (eid, s))
        # nella stessa transazione: se il processo muore prima della pulizia fisica,
        # alla riapertura la pulizia riparte (niente frammenti dimenticati nel WAL)
        c.execute("INSERT INTO meta(key, value) VALUES ('cleanup_pending', '1')"
                  " ON CONFLICT(key) DO UPDATE SET value = '1'")

    def _svuota_wal(self) -> bool:
        """True solo se SQLite conferma: con un altro lettore attivo il WAL resta, e con lui i vecchi dati."""
        occupato, _, _ = self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        return occupato == 0

    def _physical_cleanup(self) -> bool:
        """Passo 5: niente frammenti nell'indice, nel WAL o nelle pagine libere.

        False se qualcun altro stava leggendo: ``cleanup_pending`` resta a 1 e si riprova alla
        prossima apertura dell'archivio."""
        with self._maintenance_mode():
            c = self._conn
            c.execute("INSERT INTO memories_fts(memories_fts) VALUES ('rebuild')")
            c.execute("INSERT INTO memories_fts(memories_fts) VALUES ('optimize')")
            if c.execute("SELECT 1 FROM sqlite_master WHERE name='turns_fts'").fetchone():
                # il verbatim redatto non deve restare nei b-tree dell'indice turni
                c.execute("INSERT INTO turns_fts(turns_fts) VALUES ('rebuild')")
                c.execute("INSERT INTO turns_fts(turns_fts) VALUES ('optimize')")
            self._svuota_wal()
            # VACUUM usa internamente un ATTACH: l'authorizer viene sospeso solo per
            # questo comando fisso dello store, mai per SQL che arriva da fuori.
            c.set_authorizer(_allow_all)            # None non e' accettato prima di 3.11
            try:
                c.execute("VACUUM")
            except sqlite3.OperationalError:        # archivio occupato: si riprova
                return False
            finally:
                c.set_authorizer(self._authorize)
            if not self._svuota_wal():
                return False
            c.execute("UPDATE meta SET value = '0' WHERE key = 'cleanup_pending'")
            self._svuota_wal()                      # qui dentro c'e' solo la riga appena scritta
            return True

    # ---------------------------------------------------- giornale (§4.5 passo 6)

    def _journal_append(self, entry: dict) -> None:
        line = (json.dumps(entry, sort_keys=True, ensure_ascii=True) + "\n").encode("ascii")
        fd = os.open(self.journal_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            prima = os.fstat(fd).st_size
            try:
                resto = line
                while resto:
                    resto = resto[os.write(fd, resto):]
                os.fsync(fd)
            except OSError:                         # disco pieno: niente righe a meta'
                os.ftruncate(fd, prima)
                raise
        finally:
            os.close(fd)

    def _journal_coda(self) -> None:
        """Un'interruzione durante la scrittura lascia l'ultima riga a meta'. Il giornale si scrive PRIMA
        del COMMIT, quindi quella cancellazione non e' mai avvenuta (e non e' stata confermata a nessuno):
        il frammento si mette da parte e l'archivio si apre. Ogni altra riga rotta resta un errore.

        Va chiamata dentro ``_tx()``: chi cancella scrive il giornale tenendo lo stesso blocco, quindi
        una riga a meta' vista da qui non e' di qualcuno che sta ancora scrivendo."""
        if not self.journal_path.exists():
            return
        dati = self.journal_path.read_bytes()
        if not dati or dati.endswith(b"\n"):
            return
        inizio = dati.rfind(b"\n") + 1
        try:
            json.loads(dati[inizio:])
            aggiunta = b"\n"                        # riga intera, mancava solo l'a capo
        except ValueError:
            aggiunta = b""
        if aggiunta:
            with open(self.journal_path, "ab") as f:
                f.write(aggiunta); f.flush(); os.fsync(f.fileno())
            return
        scarto = self.journal_path.with_name(self.journal_path.name + ".frammento")
        fd = os.open(scarto, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(dati[inizio:] + b"\n"); f.flush(); os.fsync(f.fileno())
        os.truncate(self.journal_path, inizio)

    def _journal_entries(self) -> list[dict]:
        if not self.journal_path.exists():
            return []
        out = []
        for n, line in enumerate(self.journal_path.read_text("ascii").splitlines(), 1):
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError as exc:
                raise StoreError(f"giornale delle cancellazioni illeggibile alla riga {n}") from exc
            if entry.get("scope") != self.scope.value:
                raise ScopeViolation(f"giornale con scope estraneo alla riga {n}")
            out.append(entry)
        return out

    def _reapply_journal(self) -> int:
        """Riapplica le cancellazioni del giornale assenti dal database (es. dopo un ripristino)."""
        s = self.scope.value

        def mancanti():
            voci = self._journal_entries()
            done = {r[0] for r in self._conn.execute(
                "SELECT id FROM erasure_log WHERE scope = ? AND state = 'done'", (s,))}
            return [e for e in voci if e["plan_hash"] not in done]

        if not self.journal_path.exists():
            return 0
        try:                                    # di solito e' tutto a posto: niente blocco di scrittura
            if self.journal_path.read_bytes()[-1:] in (b"", b"\n") and not mancanti():
                return 0
        except StoreError:
            pass                                # forse una riga che un altro sta scrivendo: si rilegge sotto
        with self._tx() as c:
            self._journal_coda()
            missing = mancanti()
            for entry in missing:
                stale = c.execute("SELECT 1 FROM erasure_log WHERE id = ? AND scope = ?",
                                  (entry["plan_hash"], s)).fetchone()
                if stale:
                    raise StoreError("riga di erasure_log incompleta: archivio incoerente")
                self._apply_erasure(entry, (), reapplied=True)
        if missing:
            self._physical_cleanup()
        return len(missing)

    # ------------------------------------------------------------ backup (§4.5)

    def backup(self, dest_dir: str | os.PathLike, *, keep_days: int = 7) -> pathlib.Path:
        """Copia coerente con l'API di backup di SQLite, poi rotazione a ``keep_days`` giorni."""
        self._da_sola()
        dest = pathlib.Path(dest_dir)
        dest.mkdir(parents=True, exist_ok=True)
        now = self._clock.time()
        stamp = _dt.datetime.fromtimestamp(now, _dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        target = dest / f"{self.scope.file_stem}-{stamp}.db"
        out = sqlite3.connect(str(target))
        try:
            with self._maintenance_mode():
                self._conn.backup(out)
            # la copia e' un file solo: niente WAL e niente file di servizio accanto
            out.execute("PRAGMA journal_mode=DELETE")
        finally:
            out.close()
        os.chmod(target, 0o600)
        limit = now - keep_days * 86400
        pattern = re.compile(re.escape(self.scope.file_stem) + r"-(\d{8}T\d{12}Z)\.db")
        for old in dest.iterdir():
            m = pattern.fullmatch(old.name)
            if not m:
                continue
            when = _dt.datetime.strptime(m.group(1), "%Y%m%dT%H%M%S%fZ").replace(
                tzinfo=_dt.timezone.utc).timestamp()
            if when < limit:
                old.unlink()
                for side in ("-wal", "-shm", "-journal"):
                    old.with_name(old.name + side).unlink(missing_ok=True)
        return target

    @classmethod
    def restore(cls, backup_file: str | os.PathLike, directory: str | os.PathLike,
                scope: Scope, *, clock: Clock = SYSTEM_CLOCK,
                policy: Policy = DEFAULT_POLICY) -> "SQLiteMemoryStore":
        """Ripristina un backup e riapre lo store: il giornale viene riapplicato *prima*.

        Gli altri programmi che usano l'archivio vanno fermati prima. Tre esiti possibili:

        - riuscito: rende lo store;
        - fallito: l'errore originale, con l'archivio di prima di nuovo al suo posto;
        - incompleto (``RipristinoIncompleto``, o corrente mancata): l'archivio di prima e' intero nella
          cartella ``*.prima-del-ripristino`` e la prossima ``open`` lo rimette al suo posto da sola.

        La cartella compare con una sola rinomina quando e' completa, e con una sola rinomina sparisce
        quando il ripristino e' riuscito: in ogni istante o c'e' tutta o non serve."""
        src = pathlib.Path(backup_file)
        probe = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
        try:
            row = probe.execute("SELECT value FROM meta WHERE key = 'instance_scope'").fetchone()
        finally:
            probe.close()
        if row is None or row[0] != scope.value:
            raise ScopeViolation("il backup appartiene a un altro scope")
        path = cls.path_for(directory, scope)
        with _blocco_ripristino(path, crea=True):
            _annulla_ripristino_interrotto(path)
            tmp = path.with_name(path.name + ".restore")
            try:
                tmp.write_bytes(src.read_bytes())
                os.chmod(tmp, 0o600)
                _fsync(tmp)
                prova = sqlite3.connect(f"file:{tmp}?mode=ro", uri=True)
                try:
                    esito = prova.execute("PRAGMA integrity_check").fetchone()[0]
                except sqlite3.DatabaseError as exc:
                    esito = str(exc)
                finally:
                    prova.close()
                if esito != "ok":
                    raise StoreError("la copia da ripristinare e' danneggiata")
                _metti_da_parte(path)
            except BaseException:
                tmp.unlink(missing_ok=True)
                raise
            store = None
            try:
                for x in ("-wal", "-shm"):
                    path.with_name(path.name + x).unlink(missing_ok=True)
                os.replace(tmp, path)
                _fsync(path.parent)
                store = cls._apri(directory, scope, False, clock, policy)
                _ripristino_riuscito(path)
            except BaseException as exc:
                if store is not None:
                    store.close()
                try:
                    _annulla_ripristino_interrotto(path)
                    tmp.unlink(missing_ok=True)
                except OSError as altro:
                    raise RipristinoIncompleto(
                        f"ripristino non riuscito e archivio di prima ancora da parte in {_da_parte(path)}: "
                        "si rimette a posto alla prossima apertura") from altro
                raise exc
            return store

    # ------------------------------------------------------------ manutenzione

    # ------------------------------------------------- metadati delle prove (F4)

    META_PREFIXES = ("probe.", "m3.")

    def set_meta(self, key: str, value: str, *, scope: Scope) -> None:
        """Esiti delle prove (es. probe del modello). Solo chiavi ``probe.*``: le chiavi
        interne (scope, versione dello schema) non si toccano da fuori."""
        self._check(scope)
        if not key.startswith(self.META_PREFIXES):
            raise ValueError(f"chiave di meta non ammessa: {key}")
        with self._tx() as c:
            c.execute("INSERT INTO meta(key, value) VALUES (?, ?)"
                      " ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))

    def get_meta(self, key: str, *, scope: Scope) -> str | None:
        self._check(scope)
        if not key.startswith(self.META_PREFIXES):
            raise ValueError(f"chiave di meta non ammessa: {key}")
        row = self._conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def check_fts(self, *, scope: Scope) -> dict:
        """Controllo notturno (§4.3): integrity-check, e se fallisce ``rebuild`` con avviso."""
        self._check(scope)
        self._da_sola()
        with self._maintenance_mode():
            try:
                self._conn.execute(
                    "INSERT INTO memories_fts(memories_fts, rank) VALUES ('integrity-check', 1)")
                return {"ok": True, "rebuilt": False}
            except sqlite3.DatabaseError:
                self._conn.execute("INSERT INTO memories_fts(memories_fts) VALUES ('rebuild')")
                return {"ok": False, "rebuilt": True,
                        "warning": "indice FTS incoerente: ricostruito"}

    def audit(self, *, scope: Scope) -> list[str]:
        """Integrita' complessiva: vuoto se tutto e' in ordine (§5, test di integrita')."""
        s = self._check(scope)
        c, problems = self._conn, []
        res = c.execute("PRAGMA integrity_check").fetchall()
        if res != [("ok",)]:
            problems.append(f"integrity_check: {res}")
        fk = c.execute("PRAGMA foreign_key_check").fetchall()
        if fk:
            problems.append(f"foreign_key_check: {fk}")
        for table in DATA_TABLES:
            n = c.execute(f"SELECT count(*) FROM {table} WHERE scope <> ?", (s,)).fetchone()[0]
            if n:
                problems.append(f"{table}: {n} righe con scope estraneo")
        n_fts = c.execute("SELECT count(*) FROM memories_fts_docsize").fetchone()[0]
        n_mem = c.execute("SELECT count(*) FROM memories WHERE scope = ?", (s,)).fetchone()[0]
        if n_fts != n_mem:
            problems.append(f"FTS: {n_fts} righe indicizzate contro {n_mem} memorie")
        with self._maintenance_mode():
            try:
                c.execute("INSERT INTO memories_fts(memories_fts, rank)"
                          " VALUES ('integrity-check', 1)")
            except sqlite3.DatabaseError as exc:
                problems.append(f"FTS integrity-check: {exc}")
        return problems


_DDL_ACTIONS = frozenset(getattr(sqlite3, name) for name in (
    "SQLITE_CREATE_INDEX", "SQLITE_CREATE_TABLE", "SQLITE_CREATE_TEMP_INDEX",
    "SQLITE_CREATE_TEMP_TABLE", "SQLITE_CREATE_TEMP_TRIGGER", "SQLITE_CREATE_TEMP_VIEW",
    "SQLITE_CREATE_TRIGGER", "SQLITE_CREATE_VIEW", "SQLITE_DROP_INDEX", "SQLITE_DROP_TABLE",
    "SQLITE_DROP_TEMP_INDEX", "SQLITE_DROP_TEMP_TABLE", "SQLITE_DROP_TEMP_TRIGGER",
    "SQLITE_DROP_TEMP_VIEW", "SQLITE_DROP_TRIGGER", "SQLITE_DROP_VIEW", "SQLITE_ALTER_TABLE",
    "SQLITE_CREATE_VTABLE", "SQLITE_DROP_VTABLE",
) if hasattr(sqlite3, name))

_MEM_COLS = ("id, content, source, actor, turn_ref, ha_context_id, modality, durability,"
             " knowledge_class, status, created_at, requires_verification, expires_at,"
             " category, memory_kind, domain, event_start, event_end, axes, temporal_context,"
             " context_meta, consolidation_risk, safety_flag, superseded_by")
_MEM_COLS = ", ".join(x.strip() for x in _MEM_COLS.split(","))


def _allow_all(*_args) -> int:
    return sqlite3.SQLITE_OK


def _json_or_none(value: Any) -> str | None:
    return None if value is None else json.dumps(value, sort_keys=True, ensure_ascii=False)
