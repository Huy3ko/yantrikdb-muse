"""CLI: yantrikdb-muse record|recall|think|conflicts|digest|stats|export|import"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .adapter import MuseMemory, MemoryUnavailable, ScrubbedInput


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="yantrikdb-muse")
    p.add_argument("--db", default=os.environ.get(
        "YANTRIKDB_MUSE_DB", str(Path.home() / ".yantrikdb-muse" / "memory.db")))
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("record"); r.add_argument("text")
    r.add_argument("--sensitivity", default="normal")
    q = sub.add_parser("recall"); q.add_argument("query")
    q.add_argument("--limit", type=int, default=5)
    q.add_argument("--no-private", action="store_true")
    sub.add_parser("think"); sub.add_parser("conflicts")
    sub.add_parser("digest"); sub.add_parser("stats")
    e = sub.add_parser("export"); e.add_argument("path")
    i = sub.add_parser("import"); i.add_argument("path")
    args = p.parse_args(argv)
    try:
        mem = MuseMemory(args.db)
        if args.cmd == "record":
            out = mem.record(args.text, sensitivity=args.sensitivity)
        elif args.cmd == "recall":
            out = mem.recall(args.query, limit=args.limit,
                             include_private=not args.no_private)
        elif args.cmd == "think":
            out = mem.think()
        elif args.cmd == "conflicts":
            out = mem.conflicts()
        elif args.cmd == "digest":
            out = mem.digest()
        elif args.cmd == "stats":
            out = mem.stats()
        elif args.cmd == "export":
            Path(args.path).write_text(mem.export_markdown(), encoding="utf-8")
            out = {"exported_to": args.path}
        elif args.cmd == "import":
            out = mem.import_markdown(Path(args.path).read_text(encoding="utf-8"))
        print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
        return 0
    except (MemoryUnavailable, ScrubbedInput, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
