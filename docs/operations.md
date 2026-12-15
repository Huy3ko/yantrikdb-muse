# Operations

## Install / upgrade
`pip install .` in a venv. Engine range pinned `yantrikdb>=0.29,<0.31` (0.29.0 and 0.30.0 both
verified with the full suite). Migration 0.29 -> 0.30: schema stays v56;
upgrade the package in the venv, keep the same store, run
`yantrikdb-muse stats` and one maintenance pass to verify. Take a
`backup` first; restore refuses stores whose embedder dimension does
not match.
Store dimension is fixed at creation by the embedder; do not swap
embedders on a live store. The memory-contract skill in
`skills/persistent-memory/` is installed into Muse separately (copy the
folder into the agent's custom-skills directory); `pip install` provides
the `yantrikdb-muse` and `yantrikdb-muse-maintenance` entry points.

## Backup and restore
`MuseMemory.backup(path)` takes a consistent single-file snapshot via
SQLite's online backup API (safe with a live WAL) and verifies it with
`PRAGMA integrity_check` before atomically replacing the destination.
`MuseMemory.restore(backup, db)` holds the store lock for the whole
swap (adapter writers block instead of writing into a store being
replaced), validates that the backup is an integrity-clean YantrikDB
store — schema check included, so a foreign SQLite file is refused —
before touching the target, keeps the previous store as `<db>.bak` via
the online backup API (WAL content included), removes stale sidecars,
atomically swaps the verified copy in, and rolls back to `.bak` if the
restored store cannot be opened. A failed restore leaves the existing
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
