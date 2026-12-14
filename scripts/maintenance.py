#!/usr/bin/env python3
"""Weekly maintenance: run think(), report only what needs attention."""
import os
import sys
from pathlib import Path

from yantrikdb_muse import MuseMemory, MemoryUnavailable


def main() -> int:
    db = os.environ.get("YANTRIKDB_MUSE_DB",
                        str(Path.home() / ".yantrikdb-muse" / "memory.db"))
    try:
        mem = MuseMemory(db)
    except MemoryUnavailable as exc:
        print(f"memory unavailable: {exc}")
        return 2
    digest = mem.digest()
    conflicts = digest["conflicts"]
    triggers = digest["triggers"]
    if not conflicts and not triggers:
        print("memory maintenance: nothing needs attention")
        return 0
    print(f"memory maintenance: {len(conflicts)} open conflicts, "
          f"{len(triggers)} potential-conflict triggers")
    for t in triggers:
        print("-", t.get("reason", "potential conflict"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
