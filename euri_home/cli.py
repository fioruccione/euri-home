"""Riga di comando di Euri Home (F3, sola lettura verso Home Assistant).

    python -m euri_home.cli --dati DIR acquisisci
    python -m euri_home.cli --dati DIR resoconto --giorno 2026-12-16
    python -m euri_home.cli --dati DIR stato
    python -m euri_home.cli --dati DIR lettura --contatore gas --valore 1234.567 --chi nome

Licenza: Apache-2.0 (codice nuovo di Euri Home).
"""
from __future__ import annotations

import argparse
import datetime as _dt
import pathlib
import sys

from euri_core.ports import SYSTEM_CLOCK
from euri_core.quality import freshness
from euri_core.scope import home_scope

from . import casa
from .catalog import load_catalog
from .ha.client import HAClient, HAConfig
from .ingest import Ingestor, parse_iso
from .report import build_and_save
from .store_series import SeriesStore
from .store_sqlite import SQLiteMemoryStore

DEFAULT_CATALOG = casa.sensori()


def _open(args):
    scope = home_scope()
    data = pathlib.Path(args.dati).expanduser()
    data.mkdir(parents=True, exist_ok=True)
    store = SQLiteMemoryStore.open(data, scope, create=True)
    catalog = load_catalog(args.catalogo)
    catalog.register(store, scope=scope)
    return scope, data, store, SeriesStore(store), catalog


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="euri_home")
    ap.add_argument("--dati", required=True, help="cartella dell'archivio")
    ap.add_argument("--catalogo", default=str(DEFAULT_CATALOG))
    ap.add_argument("--ha", default=casa.CASA["home_assistant"]["url"])
    ap.add_argument("--token-file", default=HAConfig.token_file)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("acquisisci")
    r = sub.add_parser("resoconto")
    r.add_argument("--giorno", required=True)
    sub.add_parser("stato")
    le = sub.add_parser("lettura")
    le.add_argument("--contatore", required=True, choices=["gas"])
    le.add_argument("--valore", required=True, type=float)
    le.add_argument("--ora", help="ISO 8601; se manca, adesso")
    le.add_argument("--chi")
    bk = sub.add_parser("backup", help="copia coerente dell'archivio, rotazione a 7 giorni")
    bk.add_argument("--cartella", required=True)
    bk.add_argument("--giorni", type=int, default=7)
    pm = sub.add_parser("probe-modello", help="prove delle capacita' di llama-server (F4)")
    pm.add_argument("--url", default="http://127.0.0.1:8080")
    pm.add_argument("--chiave-file", default="~/.llama_api_key")
    pm.add_argument("--senza-ragionamento", action="store_true",
                    help="chat_template_kwargs enable_thinking=false (dipende dal modello)")
    args = ap.parse_args(argv)
    scope, data, store, series, catalog = _open(args)
    try:
        if args.cmd == "acquisisci":
            client = HAClient(HAConfig(base_url=args.ha, token_file=args.token_file))
            rep = Ingestor(client, series, catalog).run(scope=scope)
            print(f"acquisizione: {rep.status}; entità ok {len(rep.entities_ok)}"
                  f"/{len(catalog.entities)}; righe {sum(v for v in rep.rows.values())}")
            for k, v in sorted(rep.errors.items()):
                print(f"  errore {k}: {v}")
            for k, v in sorted(rep.unit_issues.items()):
                print(f"  unità inattesa {k}: {v} valori scartati")
            for k in rep.senza_dati:
                print(f"  nessun dato in archivio per {k}: controlla il nome e l'unità in Home Assistant")
            return 0 if rep.status == "ok" else 2
        if args.cmd == "resoconto":
            day = _dt.date.fromisoformat(args.giorno)
            rep = build_and_save(series, catalog, day, scope=scope)
            out = data / "resoconti" / f"{rep.day}.md"
            out.parent.mkdir(exist_ok=True)
            out.write_text(rep.body, encoding="utf-8")
            print(f"{out}  contenuto {rep.content_hash[:16]}  ingressi {rep.input_hash[:16]}")
            return 0
        if args.cmd == "stato":
            now = SYSTEM_CLOCK.time()
            status = series.entity_status(scope=scope)
            for e in catalog.entities:
                st = status.get(e.id)
                if st is None:
                    print(f"{e.id}: mai letto")
                    continue
                state, unit, _lc, lu, _f = st
                f = freshness(lu, now, max_age_s=e.max_age_s)
                print(f"{e.id}: {state} {unit or ''} — {f}")
            return 0
        if args.cmd == "backup":
            import sqlite3
            target = store.backup(pathlib.Path(args.cartella).expanduser(), keep_days=args.giorni)
            chk = sqlite3.connect(f"file:{target}?mode=ro", uri=True)
            try:
                res = chk.execute("PRAGMA integrity_check").fetchone()[0]
            finally:
                chk.close()
            print(f"backup {target.name}: integrità {res}")
            return 0 if res == "ok" else 2
        if args.cmd == "probe-modello":
            from .llm_openai import LLMConfig, OpenAILLM
            from .llm_probe import Prober, save_report
            llm = OpenAILLM(LLMConfig(
                base_url=args.url, api_key_file=args.chiave_file,
                chat_template_kwargs={"enable_thinking": False} if args.senza_ragionamento else None))
            rep = Prober(llm).run()
            save_report(store, rep, scope=scope)
            for c in rep.checks:
                print(f"{'ok ' if c.ok else 'NO '} {c.name:28s} {c.seconds:6.2f} s  {c.detail}")
            for line in rep.summary_it():
                print(line)
            return 0 if not any(rep.features().values()) else 2
        if args.cmd == "lettura":
            ts = parse_iso(args.ora) if args.ora else SYSTEM_CLOCK.time()
            rid, check = series.add_reading(
                args.contatore, ts, args.valore, "m³", actor=args.chi,
                max_per_day=float(catalog.settings["gas_max_m3_per_day"]), scope=scope)
            print(f"lettura {rid}: {check.status}" + (
                " — " + "; ".join(check.reasons) if check.reasons else ""))
            return 0
    finally:
        store.close()
    return 1


if __name__ == "__main__":
    sys.exit(main())
