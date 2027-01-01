"""Acquisizione da Home Assistant in sola lettura (F3).

Un giro di acquisizione:

1. fotografia degli stati attuali (freschezza dei sensori);
2. logbook: interventi sulle entita' seguite, con l'origine (persona, automazione...);
3. storico dei cambi di stato (campioni grezzi e attributi, es. setpoint delle valvole);
4. statistiche orarie di lungo periodo (medie, minimi, massimi, contatori);
5. pulizia dei campioni grezzi oltre la conservazione.

Ogni blocco e' scritto con il suo checkpoint in una transazione: un'interruzione di
HA o del processo lascia l'archivio coerente e il giro successivo riprende da li'.
Un errore su un'entita' non ferma le altre; il giro risulta ``parziale``.

Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import math
from dataclasses import dataclass, field

from euri_core.ports import SYSTEM_CLOCK, Clock
from euri_core.precedence import Change, classify_origin
from euri_core.quality import UNAVAILABLE, Sample, UnitError, parse_state
from euri_core.scope import Scope

from .catalog import Catalog, Entity
from .ha.client import HAClient, HAError, HAUnavailable
from .store_series import HourlyRow, SeriesStore

DAY = 86400.0
HOUR = 3600.0
AUTOMATION_WINDOW_S = 5.0
#: Sovrapposizioni: HA scrive con qualche secondo di ritardo e compila le statistiche
#: orarie qualche minuto dopo l'ora. Rileggere e' innocuo (righe idempotenti).
RAW_OVERLAP_S = 300.0
STATS_LAG_S = HOUR
STATS_OVERLAP_S = 3 * HOUR
#: Uno stato che arriva entro questo tempo da "unavailable" e' una riconnessione.
RECONNECT_S = 120.0


def iso(ts: float) -> str:
    return _dt.datetime.fromtimestamp(ts, _dt.timezone.utc).isoformat()


def parse_iso(text: str | None) -> float | None:
    if not text:
        return None
    return _dt.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def _cid(*parts) -> str:
    return "c_" + hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:24]


@dataclass
class RunReport:
    run_id: str
    status: str = "in_corso"
    entities_ok: list[str] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    unit_issues: dict[str, int] = field(default_factory=dict)
    rows: dict[str, int] = field(default_factory=dict)
    senza_dati: list[str] = field(default_factory=list)   # lette senza errori, ma in archivio non c'e' nessun valore

    def as_detail(self, client_stats: dict) -> dict:
        return {"entities_ok": len(self.entities_ok), "errors": self.errors,
                "unit_issues": self.unit_issues, "senza_dati": self.senza_dati, "rows": self.rows, "ha": dict(client_stats)}


class Ingestor:
    def __init__(self, client: HAClient, series: SeriesStore, catalog: Catalog, *,
                 clock: Clock = SYSTEM_CLOCK, chunk_raw_s: float = DAY,
                 chunk_stats_s: float = 31 * DAY):
        self.client = client
        self.series = series
        self.catalog = catalog
        self.clock = clock
        self.chunk_raw_s = chunk_raw_s
        self.chunk_stats_s = chunk_stats_s

    # ----------------------------------------------------------------- giro

    def run(self, *, scope: Scope) -> RunReport:
        now = self.clock.time()
        rep = RunReport(self.series.start_run(scope=scope))
        st = self.catalog.settings
        try:
            self._snapshot(scope)
        except HAError as exc:
            rep.status = "fallito"
            rep.errors["*"] = str(exc)
            self.series.end_run(rep.run_id, rep.status, rep.as_detail(self.client.stats),
                                scope=scope)
            return rep
        raw_from = now - st["raw_backfill_days"] * DAY
        stats_from = math.floor((now - st["statistics_backfill_days"] * DAY) / HOUR) * HOUR
        stat_units = {}
        try:
            self._logbook(raw_from, now, scope, rep)
            if any(e.statistics for e in self.catalog.entities):
                stat_units = self._statistic_units()
        except HAError as exc:
            rep.errors["logbook/statistiche"] = str(exc)
        for ent in self.catalog.entities:
            try:
                if ent.raw or ent.attributes:
                    self._history(ent, raw_from, now, scope, rep)
                if ent.statistics:
                    self._statistics(ent, stats_from, now, stat_units.get(ent.id), scope, rep)
                rep.entities_ok.append(ent.id)
                if (ent.raw or ent.statistics or ent.attributes) and not self.series.ha_dati(ent.id, scope=scope):
                    rep.senza_dati.append(ent.id)
            except HAError as exc:
                rep.errors[ent.id] = str(exc)
        purged = self.series.purge_raw(now - st["raw_retention_days"] * DAY, scope=scope)
        rep.rows["grezzi_eliminati"] = purged
        rep.status = "ok" if not rep.errors else (
            "fallito" if not rep.entities_ok else "parziale")
        self.series.end_run(rep.run_id, rep.status, rep.as_detail(self.client.stats), scope=scope)
        return rep

    # ------------------------------------------------------------- fotografia

    def _snapshot(self, scope: Scope) -> None:
        states = self.client.rest_get("/api/states")
        wanted = {e.id for e in self.catalog.entities}
        rows = []
        for s in states:
            if s.get("entity_id") in wanted:
                a = s.get("attributes") or {}
                rows.append((s["entity_id"], s.get("state"), a.get("unit_of_measurement"),
                             parse_iso(s.get("last_changed")),
                             parse_iso(s.get("last_reported") or s.get("last_updated"))))
        self.series.set_entity_status(rows, scope=scope)

    # ---------------------------------------------------------------- logbook

    def _logbook(self, default_from: float, now: float, scope: Scope, rep: RunReport) -> None:
        tracked = {e.id: e for e in self.catalog.entities if e.track_changes}
        cp = self.series.checkpoint("logbook", "*", scope=scope)
        start = max(default_from, cp - RAW_OVERLAP_S) if cp else default_from
        n = 0
        while start < now:
            end = min(start + self.chunk_raw_s, now)
            (entries,) = self.client.ws([{"type": "logbook/get_events",
                                          "start_time": iso(start), "end_time": iso(end)}])
            changes = []
            last_unavailable: dict[str, float] = {}
            for e in sorted(entries or [], key=lambda x: float(x.get("when") or 0)):
                eid, when = e.get("entity_id") or "", float(e.get("when") or 0)
                state = str(e.get("state", "")).lower()
                if "state" in e and state in UNAVAILABLE:
                    last_unavailable[eid] = when       # il dispositivo sparisce: non e' un intervento
                    continue
                if "state" in e and when - last_unavailable.get(eid, -1e18) <= RECONNECT_S:
                    continue                           # ricompare con il suo stato: riconnessione
                ch = self._change_from_logbook(e, tracked)
                if ch is not None:
                    changes.append(ch)
            self.series.ingest_batch(stream="logbook", entity_id="*", until_ts=end,
                                     changes=changes, scope=scope)
            n += len(changes)
            start = end
        rep.rows["interventi"] = rep.rows.get("interventi", 0) + n

    @staticmethod
    def _change_from_logbook(e: dict, tracked: dict[str, Entity]):
        eid = e.get("entity_id") or ""
        when = e.get("when")
        if when is None:
            return None
        domain = eid.split(".", 1)[0]
        if "source" in e and domain in ("automation", "script"):
            # avvio di un'automazione o di uno script di HA
            ch = Change(eid, float(when), "automazione", "avviata: " + str(e.get("source", ""))[:80])
            return (_cid(eid, when, "trigger"), ch, e.get("context_id"))
        if eid in tracked and "state" in e:
            origin = classify_origin(user_id=e.get("context_user_id"),
                                     context_event_type=e.get("context_event_type"),
                                     physical_device=tracked[eid].physical_device)
            ch = Change(eid, float(when), origin, f"stato: {str(e['state'])[:40]}")
            return (_cid(eid, when, e["state"]), ch, e.get("context_id"))
        return None

    # ---------------------------------------------------------------- storico

    def _history(self, ent: Entity, default_from: float, now: float, scope: Scope,
                 rep: RunReport) -> None:
        cp = self.series.checkpoint("raw", ent.id, scope=scope)
        start = max(default_from, cp - RAW_OVERLAP_S) if cp else default_from
        unit = None
        # si riparte dall'ultimo valore salvato: un cambio a cavallo di due giri non si perde
        last_attr: dict[str, str | None] = {}
        for name in ent.attributes:
            prev = self.series.attrs(ent.id, name, start, start, scope=scope)
            if prev:
                last_attr[name] = prev[-1][1]
        initial = cp is None
        while start < now:
            end = min(start + self.chunk_raw_s, now)
            (res,) = self.client.ws([{
                "type": "history/history_during_period", "start_time": iso(start),
                "end_time": iso(end), "entity_ids": [ent.id], "minimal_response": False,
                "no_attributes": False, "significant_changes_only": False}])
            raw, attrs, changes = [], [], []
            for item in (res or {}).get(ent.id, []):
                ts = float(item.get("lu") or item.get("lc") or 0.0)
                if ts <= 0:
                    continue
                if ts <= start and not initial:
                    # stato in vigore all'inizio della finestra, datato all'inizio: e' gia'
                    # nell'archivio, non e' un cambio. Serve solo la prima volta.
                    a0 = item.get("a") or {}
                    if "unit_of_measurement" in a0:
                        unit = a0["unit_of_measurement"]
                    continue
                a = item.get("a") or {}
                if "unit_of_measurement" in a:
                    unit = a["unit_of_measurement"]
                raw.append(Sample(ts, self._value(ent, item.get("s"), unit, rep)))
                for name in ent.attributes:
                    if name in a:
                        val = json.dumps(a[name], ensure_ascii=False)
                        if last_attr.get(name, "<nessuno>") != val:
                            if name in last_attr and name == "temperature":
                                changes.append(self._setpoint_change(ent, ts, last_attr[name],
                                                                     val, scope))
                            last_attr[name] = val
                            attrs.append((ts, name, val))
            self.series.ingest_batch(stream="raw", entity_id=ent.id, until_ts=end,
                                     raw=raw,
                                     attrs=attrs, changes=changes, scope=scope)
            rep.rows[ent.id] = rep.rows.get(ent.id, 0) + len(raw)
            start, initial = end, False

    def _value(self, ent: Entity, state, unit, rep: RunReport) -> float | None:
        if ent.id.startswith("climate."):
            s = str(state or "").lower()
            return None if s in UNAVAILABLE else (0.0 if s == "off" else 1.0)
        v = parse_state(state, quantity=ent.quantity)
        if v is None:
            return None
        try:
            return ent.canonical(v, unit)
        except UnitError:
            rep.unit_issues[ent.id] = rep.unit_issues.get(ent.id, 0) + 1
            return None

    def _setpoint_change(self, ent: Entity, ts: float, old: str | None, new: str,
                         scope: Scope):
        """HA non registra chi cambia un setpoint. Si attribuisce a un'automazione solo
        se nei secondi prima e' partita una di quelle **dichiarate** nel catalogo per
        questa entita' (``set_by``). La sola vicinanza nel tempo non basta: automazioni
        a orario partono ogni ora e farebbero da falso colpevole a ogni ora piena (caso
        reale del 19/12/2026). Nel dubbio l'origine resta sconosciuta, cioe' manuale."""
        origin = "sconosciuta"
        if ent.set_by:
            near = self.series.changes(ts - AUTOMATION_WINDOW_S, ts + 0.001, scope=scope)
            if any(c.origin == "automazione" and c.entity_id in ent.set_by for c in near):
                origin = "automazione"
        ch = Change(ent.id, ts, origin, f"setpoint {old} -> {new}")
        return (_cid(ent.id, ts, "setpoint", new), ch, None)

    # ------------------------------------------------------------ statistiche

    def _statistic_units(self) -> dict[str, str | None]:
        out = {}
        for kind in ("mean", "sum"):
            (res,) = self.client.ws([{"type": "recorder/list_statistic_ids",
                                      "statistic_type": kind}])
            for r in res or []:
                out[r["statistic_id"]] = r.get("statistics_unit_of_measurement")
        return out

    def _statistics(self, ent: Entity, default_from: float, now: float, unit: str | None,
                    scope: Scope, rep: RunReport) -> None:
        last_full_hour = math.floor((now - STATS_LAG_S) / HOUR) * HOUR
        cp = self.series.checkpoint("hourly", ent.id, scope=scope)
        start = max(default_from, cp - STATS_OVERLAP_S) if cp else default_from
        types = ["mean", "min", "max"] if ent.statistics == "measurement" else [
            "sum", "state", "change"]
        while start < last_full_hour:
            end = min(start + self.chunk_stats_s, last_full_hour)
            (res,) = self.client.ws([{
                "type": "recorder/statistics_during_period", "start_time": iso(start),
                "end_time": iso(end), "statistic_ids": [ent.id], "period": "hour",
                "types": types}])
            rows = []
            for r in (res or {}).get(ent.id, []):
                st = float(r["start"]) / (1000.0 if float(r["start"]) > 1e11 else 1.0)
                conv = {}
                for k in ("mean", "min", "max", "state", "sum", "change"):
                    v = r.get(k)
                    if v is None:
                        conv[k] = None
                        continue
                    try:
                        conv[k] = ent.canonical(float(v), unit)
                    except UnitError:
                        rep.unit_issues[ent.id] = rep.unit_issues.get(ent.id, 0) + 1
                        conv[k] = None
                rows.append(HourlyRow(st, **conv))
            self.series.ingest_batch(stream="hourly", entity_id=ent.id, until_ts=end,
                                     hourly=rows, unit=ent.canonical_unit, scope=scope)
            rep.rows[ent.id + ":ore"] = rep.rows.get(ent.id + ":ore", 0) + len(rows)
            start = end
