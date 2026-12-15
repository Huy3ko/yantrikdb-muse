"""Weekly maintenance: run think(), report only what needs attention.

Silent contract: a clean run prints nothing and exits 0, so a scheduled
job wired to notifications stays quiet. Errors go to stderr, exit 2.
A missing store is an error, never silently created: maintenance must
not mask a lost/misconfigured store by initialising an empty one.
think() runs with run_personality=False (see adapter.think); no
artificial beliefs, confidence values or feedback labels are created.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from .adapter import MuseMemory, MemoryUnavailable


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    db = os.environ.get("YANTRIKDB_MUSE_DB",
                        str(Path.home() / ".yantrikdb-muse" / "memory.db"))
    if "--db" in argv:
        idx = argv.index("--db")
        if idx + 1 >= len(argv):
            print("error: --db requires a path", file=sys.stderr)
            return 2
        db = argv[idx + 1]
    if not Path(db).expanduser().is_file():
        print(f"memory unavailable: store does not exist: {db}",
              file=sys.stderr)
        return 2
    try:
        mem = MuseMemory(db)
        mem.think()  # the one place think() belongs (F12)
        digest = mem.digest()  # read-only, privacy-filtered by default
        mem.close()
    except MemoryUnavailable as exc:
        print(f"memory unavailable: {exc}", file=sys.stderr)
        return 2
    conflicts, triggers = digest["conflicts"], digest["triggers"]
    hidden = digest["hidden_conflicts"] + digest["hidden_triggers"]
    if not conflicts and not triggers and not hidden:
        return 0  # silent when clean (F16)
    print(f"memory maintenance: {len(conflicts)} open conflicts, "
          f"{len(triggers)} pending triggers"
          + (f", {hidden} hidden by privacy tiers" if hidden else ""))
    for t in triggers:
        print("-", t.get("reason", t.get("trigger_type", "trigger")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
