# yantrikdb-muse

A lightweight cognitive memory adapter connecting [YantrikDB](https://yantrikdb.com)
with Muse personal agents.

Muse's built-in memory is flat Markdown plus search: always available, but
without contradiction detection, decay, consolidation, entity graph, or
recall explanations. This adapter adds YantrikDB as a **cognitive layer on
top** — Markdown stays the archive and fallback, YantrikDB provides
structured, historical, searchable knowledge.

## Why pull-based?

Muse has no memory lifecycle hooks (no prefetch/sync like Hermes). An
external store is pull-only: the agent must actively call it. This project
therefore ships three things together:

1. **Adapter** (`src/yantrikdb_muse/`) — record / recall / correct / forget /
   think / conflicts / digest / stats, Markdown export/import with
   idempotent sync, secret scrubbing, sensitivity tiers.
2. **Memory contract skill** (`skills/persistent-memory/`) — imperative
   standing instructions that make pull-based memory reliable.
3. **Maintenance script** (`scripts/maintenance.py`) — scheduled `think()`
   with a plain-language report; silent when nothing needs attention.

Local-first, no server, no paid embedding/inference APIs. The engine runs
embedded with its bundled embedder.

## Install

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install .
yantrikdb-muse record "Alex lives in Berlin and works as a carpenter."
yantrikdb-muse recall "Where does Alex live?"
yantrikdb-muse digest
```

Store path defaults to `~/.yantrikdb-muse/memory.db`
(override with `--db` or `YANTRIKDB_MUSE_DB`). Never commit the store.

## Python API

```python
from yantrikdb_muse import MuseMemory

mem = MuseMemory("~/.yantrikdb-muse/memory.db")
mem.record("Maria wohnt in Hamburg.", sensitivity="normal")
print(mem.recall("Wo wohnt Maria?"))
print(mem.digest())          # conflicts + triggers + stats, one call
print(mem.export_markdown()) # portable archive
```

## Documentation

- [Architecture](docs/architecture.md)
- [Muse integration](docs/muse-integration.md) — confirmed capabilities vs. instruction-based behaviour
- [Memory contract](docs/memory-contract.md)
- [Privacy and security](docs/privacy-and-security.md)
- [Operations](docs/operations.md) — backup, restore, maintenance
- [Evaluation](docs/evaluation.md) — honest test results and limitations

## Status

Experimental `v0.1.0-alpha`. Adapter MIT-licensed; the YantrikDB engine is
licensed separately (AGPL-3.0 at time of writing).
