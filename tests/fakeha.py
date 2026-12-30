"""Home Assistant finto e deterministico per i test della F3.

Stessa forma delle risposte reali osservate il 17/12/2026 (storico compresso con
``s``/``a``/``lu``, statistiche con ``start`` in millisecondi, logbook con
``context_user_id``/``context_event_type``). I valori sono funzioni del tempo, quindi
qualunque finestra si chieda la risposta e' la stessa.
"""
from __future__ import annotations

import datetime as dt
import math
from zoneinfo import ZoneInfo

from euri_home.ha.client import HAUnavailable, ReadOnlyViolation, WS_ALLOWED

ROME = ZoneInfo("Europe/Rome")
STEP = 300.0          # un campione ogni 5 minuti: abbastanza per i test, veloce


def _ts(iso: str) -> float:
    return dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def local_hour(t: float) -> float:
    d = dt.datetime.fromtimestamp(t, ROME)
    return d.hour + d.minute / 60


def grid_w(t: float) -> float:
    return 400.0 + 300.0 * (1 + math.sin(2 * math.pi * local_hour(t) / 24)) + ac_w(t)


def ac_w(t: float) -> float:
    return 800.0 if 6.5 <= local_hour(t) < 22.0 else 9.0


def boiler(t: float) -> float:
    h = local_hour(t)
    return 1.0 if (6 <= h < 8) or (18 <= h < 20) else 0.0


class FakeHA:
    """Implementa ``rest_get`` e ``ws`` come ``HAClient``, senza rete."""

    def __init__(self, *, fail_after: int | None = None, down: bool = False,
                 units: dict[str, str] | None = None, setpoint_changes=(), logbook_extra=()):
        self.calls = 0
        self.fail_after = fail_after
        self.down = down
        self.units = units or {}
        self.setpoint_changes = list(setpoint_changes)   # (ts, entity, valore)
        self.logbook_extra = list(logbook_extra)
        self.stats = {"requests": 0, "retries": 0, "failures": 0, "breaker_trips": 0}

    def _tick(self):
        self.calls += 1
        self.stats["requests"] += 1
        if self.down or (self.fail_after is not None and self.calls > self.fail_after):
            self.stats["failures"] += 1
            raise HAUnavailable("HA finto non raggiungibile")

    def rest_get(self, path, params=None):
        self._tick()
        assert path == "/api/states"
        return [{"entity_id": "sensor.contatore_rete_channel_1_potenza", "state": "700",
                 "attributes": {"unit_of_measurement": "W"},
                 "last_changed": "2026-12-16T10:00:00+00:00",
                 "last_updated": "2026-12-16T10:00:00+00:00"}]

    def ws(self, commands):
        for c in commands:
            if c["type"] not in WS_ALLOWED:
                raise ReadOnlyViolation(c["type"])
        self._tick()
        return [getattr(self, "_" + c["type"].replace("/", "_"))(c) for c in commands]

    # ------------------------------------------------------------- comandi

    def _recorder_list_statistic_ids(self, c):
        out = [{"statistic_id": e, "statistics_unit_of_measurement": u}
               for e, u in (("sensor.contatore_rete_channel_1_energia", "kWh"),
                            ("sensor.gas_stimato", "m³"),
                            ("sensor.contatore_linea_prese_potenza_di_fase_a",
                             self.units.get("prese", "kW")))]
        return out

    def _recorder_statistics_during_period(self, c):
        start, end = _ts(c["start_time"]), _ts(c["end_time"])
        out = {}
        for eid in c["statistic_ids"]:
            rows = []
            h = math.ceil(start / 3600) * 3600
            while h < end:
                rows.append(self._stat_row(eid, h))
                h += 3600
            out[eid] = [r for r in rows if r is not None]
        return out

    def _stat_row(self, eid: str, h: float):
        ms = int(h * 1000)
        if eid == "sensor.contatore_rete_channel_1_energia":
            return {"start": ms, "end": ms + 3_600_000, "change": 0.7, "sum": h / 3600 * 0.7,
                    "state": 1000 + h / 3600 * 0.7}
        if eid == "sensor.gas_stimato":
            ch = 0.6 if boiler(h + 1) else 0.0
            return {"start": ms, "end": ms + 3_600_000, "change": ch, "sum": None, "state": None}
        if eid == "sensor.contatore_linea_prese_potenza_di_fase_a":
            return {"start": ms, "end": ms + 3_600_000, "mean": 0.25, "min": 0.1, "max": 0.6}
        if eid in ("sensor.temperatura_esterna_meteo", "sensor.termometro_2_temperatura"):
            v = 8.0 + 4 * math.sin(2 * math.pi * local_hour(h) / 24)
            return {"start": ms, "end": ms + 3_600_000, "mean": v, "min": v - 0.5, "max": v + 0.5}
        return None

    def _history_history_during_period(self, c):
        start, end = _ts(c["start_time"]), _ts(c["end_time"])
        out = {}
        for eid in c["entity_ids"]:
            items = []
            t = math.ceil(start / STEP) * STEP
            first = True
            while t < end:
                item = self._hist_item(eid, t, first)
                if item is not None:
                    items.append(item)
                    first = False
                t += STEP
            for ts, ent, val in self.setpoint_changes:
                if ent == eid and start <= ts < end:
                    items.append({"s": "heat", "a": {"temperature": val}, "lu": ts})
            items.sort(key=lambda i: i["lu"])
            out[eid] = items
        return out

    def _hist_item(self, eid: str, t: float, first: bool):
        unit_a = lambda u: {"unit_of_measurement": u} if first else {}  # noqa: E731
        if eid == "sensor.contatore_rete_channel_1_potenza":
            return {"s": f"{grid_w(t):.1f}", "a": unit_a("W"), "lu": t}
        if eid == "sensor.cucina_climatizzatore_potenza":
            u = self.units.get("clima", "W")
            v = ac_w(t) / (1000.0 if u == "kW" else 1.0)
            return {"s": f"{v:.4f}", "a": unit_a(u), "lu": t}
        if eid == "binary_sensor.caldaia_accesa_stima":
            return {"s": "on" if boiler(t) else "off", "lu": t}
        if eid.startswith("climate."):
            return {"s": "unknown", "a": {"temperature": 19.0, "current_temperature": 22.0},
                    "lu": t} if first else None
        return None

    def _logbook_get_events(self, c):
        start, end = _ts(c["start_time"]), _ts(c["end_time"])
        return [e for e in self.logbook_extra if start <= e["when"] < end]
