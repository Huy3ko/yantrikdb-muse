"""CLI: yantrikdb-muse record|recall|correct|forget|history|think|
conflicts|digest|stats|entities|entity-profile|export|import|backup|restore

Privacy defaults are safe: private and never_proactive records are
excluded unless --include-private / --include-never-proactive is given.
--db may appear before or after the subcommand.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .adapter import MuseMemory, MemoryUnavailable, ScrubbedInput

_DEFAULT_DB = os.environ.get(
    "YANTRIKDB_MUSE_DB", str(Path.home() / ".yantrikdb-muse" / "memory.db"))


def _privacy_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--include-private", action="store_true",
                        help="include private-tier records")
    parser.add_argument("--include-never-proactive", action="store_true",
                        help="include never_proactive-tier records")


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="yantrikdb-muse")
    p.add_argument("--db", default=_DEFAULT_DB)
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name: str) -> argparse.ArgumentParser:
        sp = sub.add_parser(name)
        sp.add_argument("--db", default=argparse.SUPPRESS,
                        help="store path (may also precede subcommand)")
        return sp

    r = add("record"); r.add_argument("text")
    r.add_argument("--sensitivity", default="normal")
    r.add_argument("--source", default="system", help="provenance; user only for verbatim user statements")
    r.add_argument("--domain", default="general")
    r.add_argument("--importance", type=float, default=0.6)

    q = add("recall"); q.add_argument("query")
    q.add_argument("--limit", type=int, default=5)
    _privacy_flags(q)
    q.add_argument("--no-private", action="store_true",
                   help="deprecated: private is excluded by default")

    c = add("correct"); c.add_argument("rid"); c.add_argument("text")
    c.add_argument("--reason", required=True)
    c.add_argument("--sensitivity", default=None)
    _privacy_flags(c)

    f = add("forget"); f.add_argument("rid")
    h = add("history"); h.add_argument("rid"); _privacy_flags(h)
    th = add("think"); _privacy_flags(th)
    cf = add("conflicts"); _privacy_flags(cf)
    d = add("digest"); _privacy_flags(d)
    add("stats")
    en = add("entities"); en.add_argument("query", nargs="?", default=""); _privacy_flags(en)
    ep = add("entity-profile"); ep.add_argument("name"); _privacy_flags(ep)
    e = add("export"); e.add_argument("path"); _privacy_flags(e)
    i = add("import"); i.add_argument("path")
    b = add("backup"); b.add_argument("path")
    rs = add("restore"); rs.add_argument("backup")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    db = getattr(args, "db", _DEFAULT_DB)
    priv = {"include_private": getattr(args, "include_private", False),
            "include_never_proactive":
                getattr(args, "include_never_proactive", False)}
    try:
        if args.cmd == "restore":
            mem = MuseMemory.restore(args.backup, db)
            out = {"restored_to": db, "stats": mem.stats()["active_memories"]}
            print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
            mem.close()
            return 0
        mem = MuseMemory(db)
        if args.cmd == "record":
            out = mem.record(args.text, sensitivity=args.sensitivity,
                             source=args.source, domain=args.domain,
                             importance=args.importance)
        elif args.cmd == "recall":
            out = mem.recall(args.query, limit=args.limit, **priv)
        elif args.cmd == "correct":
            out = mem.correct(args.rid, args.text, reason=args.reason,
                              sensitivity=args.sensitivity, **priv)
        elif args.cmd == "forget":
            out = {"forgotten": mem.forget(args.rid)}
        elif args.cmd == "history":
            out = mem.history(args.rid, **priv)
        elif args.cmd == "think":
            out = mem.think(**priv)
        elif args.cmd == "conflicts":
            out = mem.conflicts(**priv)
        elif args.cmd == "digest":
            out = mem.digest(**priv)
        elif args.cmd == "stats":
            out = mem.stats()
        elif args.cmd == "entities":
            out = mem.entities(args.query, **priv)
        elif args.cmd == "entity-profile":
            out = mem.entity_profile(args.name, **priv)
        elif args.cmd == "export":
            Path(args.path).write_text(mem.export_markdown(**priv),
                                       encoding="utf-8")
            out = {"exported_to": args.path}
        elif args.cmd == "import":
            out = mem.import_markdown(Path(args.path).read_text(encoding="utf-8"))
        elif args.cmd == "backup":
            out = {"backup": str(mem.backup(args.path))}
        print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
        mem.close()
        return 0
    except (MemoryUnavailable, ScrubbedInput, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
