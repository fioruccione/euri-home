"""Catalogo dei sensori (``config/sensors.yaml``): caricato, validato, mai eseguito.

Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import pathlib
from dataclasses import dataclass, field

import jsonschema
import yaml

from euri_core.evidence import LineageNode
from euri_core.quality import CANONICAL, UNITS, UnitError, to_canonical
from euri_core.scope import Scope

SCHEMA = {
    "type": "object",
    "required": ["version", "settings", "entities"],
    "additionalProperties": False,
    "properties": {
        "version": {"const": 1},
        "settings": {"type": "object"},
        "entities": {"type": "array", "minItems": 1, "items": {
            "type": "object",
            "required": ["id", "role", "quantity", "unit", "kind", "reliability"],
            "additionalProperties": False,
            "properties": {
                "id": {"type": "string", "pattern": r"^[a-z_]+\.[a-z0-9_]+$"},
                "role": {"type": "string", "pattern": r"^[a-z0-9_]+$"},
                "quantity": {"enum": sorted(UNITS)},
                "unit": {"type": "string"},
                "kind": {"enum": ["measured", "estimated", "calculated"]},
                "reliability": {"enum": ["alta", "media", "bassa"]},
                "raw": {"type": "boolean"},
                "statistics": {"enum": ["measurement", "sum"]},
                "cumulative": {"type": "boolean"},
                "bounds": {"type": "array", "items": {"type": "number"},
                           "minItems": 2, "maxItems": 2},
                "max_step": {"type": "number", "exclusiveMinimum": 0},
                "max_rate_per_h": {"type": "number", "exclusiveMinimum": 0},
                "max_hold_s": {"type": "number", "exclusiveMinimum": 0},
                "max_age_s": {"type": "number", "exclusiveMinimum": 0},
                "attributes": {"type": "array", "items": {"type": "string"}},
                "track_changes": {"type": "boolean"},
                "physical_device": {"type": "boolean"},
                "parent": {"type": "string"},
                "note": {"type": "string"},
                "set_by": {"type": "array", "uniqueItems": True, "items": {
                    "type": "string", "pattern": "^(automation|script)\\.[a-z0-9_]+$"}},
            },
        }},
    },
}

DEFAULT_SETTINGS = {
    "timezone": "Europe/Rome", "raw_retention_days": 31, "raw_backfill_days": 10,
    "statistics_backfill_days": 400, "load_threshold_w": 3000, "ac_on_threshold_w": 50,
    "ac_min_off_s": 600, "gas_price_eur_m3": None, "gas_max_m3_per_day": 25,
}


class CatalogError(ValueError):
    pass


@dataclass(frozen=True)
class Entity:
    id: str
    role: str
    quantity: str
    unit: str
    kind: str
    reliability: str
    raw: bool = False
    statistics: str | None = None
    cumulative: bool = False
    bounds: tuple[float, float] | None = None
    max_step: float | None = None
    max_rate_per_h: float | None = None
    max_hold_s: float = 6 * 3600.0
    max_age_s: float = 6 * 3600.0
    attributes: tuple[str, ...] = ()
    track_changes: bool = False
    physical_device: bool = False
    parent: str | None = None
    note: str = ""
    #: automazioni/script di HA che comandano questa entita' (dichiarati a mano)
    set_by: tuple[str, ...] = ()

    def canonical(self, value: float, unit: str | None) -> float:
        """Valore nell'unita' canonica; se HA dichiara un'unita' diversa, si converte o si rifiuta."""
        return to_canonical(value, unit if unit is not None else self.unit, self.quantity)

    @property
    def canonical_unit(self) -> str:
        return CANONICAL[self.quantity]

    @property
    def source_id(self) -> str:
        return f"sensor:{self.id}"


@dataclass(frozen=True)
class Catalog:
    entities: tuple[Entity, ...]
    settings: dict = field(default_factory=dict)

    def by_role(self, role: str) -> Entity | None:
        return next((e for e in self.entities if e.role == role), None)

    def by_id(self, entity_id: str) -> Entity | None:
        return next((e for e in self.entities if e.id == entity_id), None)

    def lineage(self) -> list[LineageNode]:
        """Nodi di ``source_lineage`` in ordine topologico (genitori prima dei figli)."""
        ordered, seen = [], set()

        def visit(e: Entity, path: tuple[str, ...]):
            if e.id in seen:
                return
            if e.id in path:
                raise CatalogError("ciclo nei genitori: " + " -> ".join(path + (e.id,)))
            if e.parent:
                visit(self.by_id(e.parent), path + (e.id,))
            seen.add(e.id)
            ordered.append(LineageNode(e.source_id, f"sensor:{e.parent}" if e.parent else None,
                                       True, e.kind == "estimated"))
        for e in self.entities:
            visit(e, ())
        return ordered

    def register(self, store, *, scope: Scope) -> int:
        for node in self.lineage():
            store.register_source(node, scope=scope)
        return len(self.entities)


def load_catalog(path: str | pathlib.Path) -> Catalog:
    data = yaml.safe_load(pathlib.Path(path).read_text(encoding="utf-8"))
    try:
        jsonschema.validate(data, SCHEMA)
    except jsonschema.ValidationError as exc:
        raise CatalogError(f"catalogo non valido: {exc.message}") from None
    ids, roles, entities = set(), set(), []
    for raw in data["entities"]:
        if raw["id"] in ids or raw["role"] in roles:
            raise CatalogError(f"voce duplicata: {raw['id']} / {raw['role']}")
        ids.add(raw["id"])
        roles.add(raw["role"])
        try:
            to_canonical(1.0, raw["unit"], raw["quantity"])
        except UnitError as exc:
            raise CatalogError(f"{raw['id']}: {exc}") from None
        kw = dict(raw)
        for key in ("bounds", "attributes", "set_by"):
            if key in kw:
                kw[key] = tuple(kw[key])
        # limiti e salti si scrivono nell'unita' dichiarata; il codice lavora in quella canonica
        if "bounds" in kw:
            kw["bounds"] = tuple(to_canonical(v, raw["unit"], raw["quantity"]) for v in kw["bounds"])
        if "max_step" in kw:
            kw["max_step"] = abs(to_canonical(kw["max_step"], raw["unit"], raw["quantity"])
                                 - to_canonical(0.0, raw["unit"], raw["quantity"]))
        entities.append(Entity(**kw))
    for e in entities:
        if e.parent and e.parent not in ids:
            raise CatalogError(f"{e.id}: genitore sconosciuto {e.parent}")
        if e.kind == "calculated" and e.statistics and not e.parent and not e.track_changes:
            raise CatalogError(f"{e.id}: un valore calcolato deve dichiarare da cosa deriva")
        if e.cumulative and e.statistics != "sum":
            raise CatalogError(f"{e.id}: un contatore cumulativo usa statistics: sum")
    settings = {**DEFAULT_SETTINGS, **(data.get("settings") or {})}
    cat = Catalog(tuple(entities), settings)
    cat.lineage()
    return cat
