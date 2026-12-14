# Operations

## Install / upgrade
`pip install .` in a venv. Engine pinned `yantrikdb>=0.29`. Store dimension
is fixed at creation by the embedder; do not swap embedders on a live store.

## Backup and restore
`MuseMemory.backup(path)` closes the engine, copies db + `-wal` + `-shm`,
and reopens. A naive file copy loses recent writes still in the WAL — this
was found by the test suite, not by reading docs. Restore copies back and
opens. Also keep a Markdown export as the human-readable archive.

## Maintenance
Schedule `scripts/maintenance.py` weekly (Muse cron). It runs `think()`,
prints conflicts/triggers in plain language, and exits silently (code 0,
short output) when nothing needs attention. Do not notify on every trigger.

## Health check
`yantrikdb-muse stats` — active memories, open conflicts, store path,
embedder identity (may be `None` with the bundled embedder in 0.29.0;
upstream improvement candidate).
