"""Serie dei sensori, letture, interventi e resoconti nello stesso archivio (F3).

Usa la connessione, l'authorizer, le transazioni e il controllo dello scope di
``SQLiteMemoryStore``: un solo file per scope, le stesse sette difese (§5).

Conservazione: i campioni grezzi (ogni cambio di stato) restano ``raw_retention_days``
giorni; le medie orarie e i resoconti giornalieri restano per sempre.

Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Iterable, Sequence

from euri_core.measure import ReadingCheck, check_meter_reading
from euri_core.precedence import Change
from euri_core.quality import Sample
from euri_core.scope import Scope

from .store_sqlite import SQLiteMemoryStore


@dataclass(frozen=True)
class HourlyRow:
    start_ts: float
    mean: float | None = None
    min: float | None = None
    max: float | None = None
    state: float | None = None
    sum: float | None = None
    change: float | None = None


@dataclass(frozen=True)
class Reading:
    id: str
    meter: str
    ts: float
    value: float
    unit: str
    actor: str | None
    status: str
    reasons: tuple[str, ...]


class SeriesStore:
    def __init__(self, store: SQLiteMemoryStore):
        self._st = store
        self.scope = store.scope

    @property
    def _conn(self):
        return self._st._conn

    def _check(self, scope: Scope) -> str:
        return self._st._check(scope)

    # ------------------------------------------------------------ acquisizione

    def ingest_batch(self, *, stream: str, entity_id: str, until_ts: float, scope: Scope,
                     raw: Sequence[Sample] = (), hourly: Sequence[HourlyRow] = (),
                     unit: str = "", attrs: Sequence[tuple[float, str, str | None]] = (),
                     changes: Sequence[tuple[str, Change, str | None]] = ()) -> None:
        """Dati di un'entita' *e* checkpoint nella stessa transazione.

        Se il processo muore a meta', non resta niente di parziale e il checkpoint non
        avanza: la volta dopo si riparte dallo stesso punto. Le righe sono idempotenti
        (stessa chiave = stessa riga), quindi ripetere un intervallo non duplica nulla.
        """
        s = self._check(scope)
        now = self._st._clock.time()
        with self._st._tx() as c:
            c.executemany(
                "INSERT INTO samples_raw(entity_id, scope, ts, value) VALUES (?,?,?,?)"
                " ON CONFLICT(entity_id, ts, scope) DO UPDATE SET value = excluded.value",
                [(entity_id, s, x.ts, x.value) for x in raw])
            c.executemany(
                "INSERT INTO samples_hourly(entity_id, scope, start_ts, mean, min, max, state,"
                " sum, change, unit, fetched_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(entity_id, start_ts, scope) DO UPDATE SET mean = excluded.mean,"
                " min = excluded.min, max = excluded.max, state = excluded.state,"
                " sum = excluded.sum, change = excluded.change, unit = excluded.unit,"
                " fetched_at = excluded.fetched_at",
                [(entity_id, s, h.start_ts, h.mean, h.min, h.max, h.state, h.sum, h.change,
                  unit, now) for h in hourly])
            c.executemany(
                "INSERT INTO attr_changes(entity_id, scope, ts, attribute, value)"
                " VALUES (?,?,?,?,?) ON CONFLICT(entity_id, attribute, ts, scope)"
                " DO UPDATE SET value = excluded.value",
                [(entity_id, s, ts, a, v) for ts, a, v in attrs])
            c.executemany(
                "INSERT INTO ha_changes(id, scope, entity_id, ts, origin, what, context_id)"
                " VALUES (?,?,?,?,?,?,?) ON CONFLICT(id, scope) DO NOTHING",
                [(cid, s, ch.entity_id, ch.ts, ch.origin, ch.what, ctx)
                 for cid, ch, ctx in changes])
            c.execute(
                "INSERT INTO ingest_checkpoints(stream, entity_id, scope, until_ts, updated_at)"
                " VALUES (?,?,?,?,?) ON CONFLICT(stream, entity_id, scope)"
                " DO UPDATE SET until_ts = max(until_ts, excluded.until_ts),"
                " updated_at = excluded.updated_at",
                (stream, entity_id, s, float(until_ts), now))

    def checkpoint(self, stream: str, entity_id: str, *, scope: Scope) -> float | None:
        s = self._check(scope)
        row = self._conn.execute(
            "SELECT until_ts FROM ingest_checkpoints WHERE stream = ? AND entity_id = ?"
            " AND scope = ?", (stream, entity_id, s)).fetchone()
        return row[0] if row else None

    def set_entity_status(self, rows: Iterable[tuple[str, str | None, str | None, float | None,
                                                      float | None]], *, scope: Scope) -> None:
        s = self._check(scope)
        now = self._st._clock.time()
        with self._st._tx() as c:
            c.executemany(
                "INSERT INTO entity_status(entity_id, scope, state, unit, last_changed,"
                " last_updated, fetched_at) VALUES (?,?,?,?,?,?,?)"
                " ON CONFLICT(entity_id, scope) DO UPDATE SET state = excluded.state,"
                " unit = excluded.unit, last_changed = excluded.last_changed,"
                " last_updated = excluded.last_updated, fetched_at = excluded.fetched_at",
                [(e, s, st, u, lc, lu, now) for e, st, u, lc, lu in rows])

    def entity_status(self, *, scope: Scope) -> dict[str, tuple]:
        s = self._check(scope)
        return {r[0]: r[1:] for r in self._conn.execute(
            "SELECT entity_id, state, unit, last_changed, last_updated, fetched_at"
            " FROM entity_status WHERE scope = ?", (s,))}

    def start_run(self, *, scope: Scope) -> str:
        s = self._check(scope)
        rid = f"run_{self._st._clock.uuid4().hex}"
        with self._st._tx() as c:
            c.execute("INSERT INTO ingest_runs(id, scope, started_at, status) VALUES (?,?,?,"
                      "'in_corso')", (rid, s, self._st._clock.time()))
        return rid

    def end_run(self, run_id: str, status: str, detail: dict, *, scope: Scope) -> None:
        s = self._check(scope)
        with self._st._tx() as c:
            c.execute("UPDATE ingest_runs SET ended_at = ?, status = ?, detail = ?"
                      " WHERE id = ? AND scope = ?",
                      (self._st._clock.time(), status, json.dumps(detail, sort_keys=True),
                       run_id, s))

    def runs(self, start: float, end: float, *, scope: Scope) -> list[tuple]:
        s = self._check(scope)
        return self._conn.execute(
            "SELECT id, started_at, ended_at, status, detail FROM ingest_runs"
            " WHERE scope = ? AND started_at >= ? AND started_at < ? ORDER BY started_at",
            (s, start, end)).fetchall()

    # -------------------------------------------------------------- lettura

    def raw(self, entity_id: str, start: float, end: float, *, scope: Scope) -> list[Sample]:
        """Campioni nella finestra *piu'* l'ultimo precedente (il valore in vigore all'inizio)."""
        s = self._check(scope)
        before = self._conn.execute(
            "SELECT ts, value FROM samples_raw WHERE entity_id = ? AND scope = ? AND ts <= ?"
            " ORDER BY ts DESC LIMIT 1", (entity_id, s, start)).fetchall()
        rows = self._conn.execute(
            "SELECT ts, value FROM samples_raw WHERE entity_id = ? AND scope = ? AND ts > ?"
            " AND ts < ? ORDER BY ts", (entity_id, s, start, end)).fetchall()
        return [Sample(t, v) for t, v in before + rows]

    def hourly(self, entity_id: str, start: float, end: float, *, scope: Scope) -> list[tuple]:
        s = self._check(scope)
        return self._conn.execute(
            "SELECT start_ts, mean, min, max, state, sum, change, unit FROM samples_hourly"
            " WHERE entity_id = ? AND scope = ? AND start_ts >= ? AND start_ts < ?"
            " ORDER BY start_ts", (entity_id, s, start, end)).fetchall()

    def ha_dati(self, entity_id: str, *, scope: Scope) -> bool:
        """C'e' almeno un valore in archivio? Averlo nel catalogo non basta."""
        s = self._check(scope)
        return bool(self._conn.execute(
            "SELECT EXISTS(SELECT 1 FROM samples_hourly WHERE entity_id = :e AND scope = :s AND"
            " coalesce(mean, min, max, state, sum, change) IS NOT NULL)"
            " OR EXISTS(SELECT 1 FROM samples_raw WHERE entity_id = :e AND scope = :s AND value IS NOT NULL)"
            " OR EXISTS(SELECT 1 FROM attr_changes WHERE entity_id = :e AND scope = :s AND value IS NOT NULL)",
            {"e": entity_id, "s": s}).fetchone()[0])

    def attrs(self, entity_id: str, attribute: str, start: float, end: float, *,
              scope: Scope) -> list[tuple[float, str | None]]:
        s = self._check(scope)
        before = self._conn.execute(
            "SELECT ts, value FROM attr_changes WHERE entity_id = ? AND attribute = ?"
            " AND scope = ? AND ts <= ? ORDER BY ts DESC LIMIT 1",
            (entity_id, attribute, s, start)).fetchall()
        rows = self._conn.execute(
            "SELECT ts, value FROM attr_changes WHERE entity_id = ? AND attribute = ?"
            " AND scope = ? AND ts > ? AND ts < ? ORDER BY ts",
            (entity_id, attribute, s, start, end)).fetchall()
        return before + rows

    def changes(self, start: float, end: float, *, scope: Scope) -> list[Change]:
        s = self._check(scope)
        return [Change(e, t, o, w) for e, t, o, w in self._conn.execute(
            "SELECT entity_id, ts, origin, what FROM ha_changes WHERE scope = ? AND ts >= ?"
            " AND ts < ? ORDER BY ts, entity_id, id", (s, start, end))]

    # ------------------------------------------------------- letture a mano

    def add_reading(self, meter: str, ts: float, value: float, unit: str, *, actor: str | None,
                    max_per_day: float, scope: Scope) -> tuple[str, ReadingCheck]:
        """Lettura del contatore fatta da una persona: controllata, mai corretta."""
        s = self._check(scope)
        with self._st._tx() as c:
            prev = [(t, v) for t, v in c.execute(
                "SELECT ts, value FROM readings WHERE meter = ? AND scope = ? AND status = 'ok'",
                (meter, s))]
            check = check_meter_reading(value, ts, prev, max_per_day=max_per_day)
            rid = f"r_{self._st._clock.uuid4().hex}"
            c.execute("INSERT INTO readings(id, scope, meter, ts, value, unit, actor, status,"
                      " reasons, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (rid, s, meter, float(ts), float(value), unit, actor, check.status,
                       json.dumps(list(check.reasons), ensure_ascii=False),
                       self._st._clock.time()))
        return rid, check

    def readings(self, meter: str, *, scope: Scope) -> list[Reading]:
        s = self._check(scope)
        return [Reading(r[0], r[1], r[2], r[3], r[4], r[5], r[6], tuple(json.loads(r[7])))
                for r in self._conn.execute(
                    "SELECT id, meter, ts, value, unit, actor, status, reasons FROM readings"
                    " WHERE meter = ? AND scope = ? ORDER BY ts", (meter, s))]

    # ------------------------------------------------------------ resoconti

    def save_report(self, day: str, version: str, input_hash: str, content_hash: str,
                    body: str, data: str, *, scope: Scope) -> None:
        s = self._check(scope)
        with self._st._tx() as c:
            c.execute("INSERT INTO daily_reports(day, scope, version, input_hash, content_hash,"
                      " body, data) VALUES (?,?,?,?,?,?,?) ON CONFLICT(day, version, scope)"
                      " DO UPDATE SET input_hash = excluded.input_hash,"
                      " content_hash = excluded.content_hash, body = excluded.body,"
                      " data = excluded.data", (day, s, version, input_hash, content_hash,
                                                body, data))

    def report(self, day: str, version: str, *, scope: Scope) -> tuple | None:
        s = self._check(scope)
        return self._conn.execute(
            "SELECT input_hash, content_hash, body, data FROM daily_reports WHERE day = ?"
            " AND version = ? AND scope = ?", (day, version, s)).fetchone()

    # --------------------------------------------------------- conservazione

    def purge_raw(self, older_than: float, *, scope: Scope) -> int:
        """Toglie i campioni grezzi vecchi: le medie orarie restano."""
        s = self._check(scope)
        with self._st._tx() as c:
            return c.execute("DELETE FROM samples_raw WHERE scope = ? AND ts < ?",
                             (s, float(older_than))).rowcount
