# Operations

## Install / upgrade
`pip install .` in a venv. Engine range pinned `yantrikdb>=0.29,<0.31` (0.29.0 and 0.30.0 both
verified with the full suite). Migration 0.29 -> 0.30: schema stays v56;
upgrade the package in the venv, keep the same store, run
`yantrikdb-muse stats` and one maintenance pass to verify. Take a
`backup` first; restore refuses stores whose schema version or embedder
identity (name/digest/dimension) does not match.
Store dimension is fixed at creation by the embedder; do not swap
embedders on a live store. The memory-contract skill in
`skills/persistent-memory/` is installed into Muse separately (copy the
folder into the agent's custom-skills directory); `pip install` provides
the `yantrikdb-muse` and `yantrikdb-muse-maintenance` entry points.

## Platform scope and locking
Linux and macOS use an advisory `fcntl.flock` on the canonical store path. On
Windows this cross-process lock is a **no-op**; the exclusive restore,
concurrent-writer and SIGBUS-sidecar guarantees in this document do not apply
there. Treat Windows as single-process-only and non-production.
No platform-independent security guarantee is claimed beyond the tested POSIX
implementation.

## Backup and restore
Exclusive store contract (v0.4): every adapter operation —
constructor, recall, think, writes, backup, restore, close — holds
the same cross-process exclusive lock on the canonical (resolved)
store path for its whole duration. Reads serialise too; safety over
comfort. Symlink aliases share one store and one lock.
`MuseMemory.backup(path)` byte-snapshots the store files under that
lock and runs SQLite's online backup API only against the snapshot
copy — stdlib sqlite3 never opens the live store/WAL (two SQLite
libraries against one live WAL are a SIGBUS hazard, F6). The result
is a verified single file.
`MuseMemory.restore(backup, db)` holds the lock for the whole swap,
validates the backup strictly before touching the target (integrity,
YantrikDB schema, supported `schema_version` — v56 only — and complete
embedder name/digest/dimension matching the existing target; unknown
or incomplete identity is refused, never repaired), keeps the
previous store as single-file `<db>.bak`, removes sidecars under the
exclusive contract, atomically swaps the verified copy in, verifies
the restored embedder identity, and rolls back to `.bak` on failure.
Restore refuses while any MuseMemory handle is open on the target
in any process (open-handle registry): idle handles mmap the WAL
-shm, and swapping sidecars under them is the F6 SIGBUS. Close all
handles first; the CLI restore path does this naturally. A failed restore leaves the existing
store untouched. Handles opened before a restore detect the replaced
file and refuse further reads/writes with `MemoryUnavailable` instead of
silently losing writes — reopen them. Still, close handles and stop
agents before restoring when you can. Also keep a Markdown export as the human-readable archive — note the
default export contains only the normal tier.

## Maintenance
Schedule `yantrikdb-muse-maintenance` weekly (Muse cron). It runs
`think()` with personality derivation off (the only place it runs
automatically; no artificial beliefs/confidence/feedback labels are
created), then a read-only,
privacy-filtered digest. A clean run prints **nothing** and exits 0, so
notification wiring stays silent; findings print in plain language;
errors go to stderr with exit 2.

## Health check
`yantrikdb-muse stats` — active memories, open conflicts, pending
triggers, store path, embedder identity (name/digest/dim as recorded by
the engine).

A missing store is an error (exit 2, nothing created), as is a corrupted
store — maintenance never masks a lost store by initialising an empty
one.
