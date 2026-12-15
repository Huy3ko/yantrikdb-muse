<div align="center">

<img src="assets/hero.png" alt="Local-first memory adapter illustration" width="640">

### Memory that knows what to forget.

*A cognitive memory layer for Muse personal agents — the YantrikDB engine<br>above the Markdown archive: conflicts, history, provenance, privacy tiers,<br>explainable recall. Local-first, no server, no paid APIs.*

[![tests](https://img.shields.io/badge/tests-107%2F107%20·%20engine%200.29%20%2B%200.30-2ea44f?style=flat-square)](docs/evaluation.md)
[![version](https://img.shields.io/badge/version-0.4.1--alpha-0969da?style=flat-square)](CHANGELOG.md)
[![review](https://img.shields.io/badge/independent%20review-accepted-8250df?style=flat-square)](https://github.com/Huy3ko/yantrikdb-muse/issues/2)

</div>

---

Muse's built-in memory is flat Markdown plus search: always available, but
without contradiction detection, decay, consolidation, entity graph, or
recall explanations. This adapter adds YantrikDB as a **cognitive layer on
top** — Markdown stays the archive and fallback, YantrikDB provides
structured, historical, searchable knowledge.

## Why pull-based?

Muse has no memory lifecycle hooks (no prefetch/sync like Hermes). An
external store is pull-only: the agent must actively call it. This project
therefore consists of three parts (the skill folder is copied into
Muse separately; `pip install` provides adapter, CLI and maintenance):

1. **Adapter** (`src/yantrikdb_muse/`) — record / recall / correct / forget /
   history / think / conflicts / digest / stats / backup / restore,
   Markdown snapshot export + additive import, secret refusal, sensitivity
   tiers enforced on every read path with safe defaults.
2. **Memory contract skill** (`skills/persistent-memory/`) — imperative
   standing instructions that make pull-based memory reliable.
3. **Maintenance** (`yantrikdb-muse-maintenance`) — scheduled `think()`
   with a plain-language report; prints nothing when clean.

Local-first, no server, no paid embedding/inference APIs. The engine runs
embedded with its bundled embedder.

## Install

The adapter supports POSIX systems (Linux and macOS) in this alpha. On
Windows the store lock is a no-op, so the exclusive restore/concurrent-writer
guarantees are not provided; do not use concurrent or production workflows
there.

```bash
git clone https://github.com/Huy3ko/yantrikdb-muse.git
cd yantrikdb-muse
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
mem.record("Alex wohnt in Hamburg.", sensitivity="normal")
print(mem.recall("Wo wohnt Alex?"))
print(mem.digest())          # read-only: conflicts + triggers + stats
print(mem.export_markdown()) # portable archive
```

## Documentation

- [Architecture](docs/architecture.md)
- [Muse integration](docs/muse-integration.md) — confirmed capabilities vs. instruction-based behaviour
- [Memory contract](docs/memory-contract.md)
- [Privacy and security](docs/privacy-and-security.md)
- [Operations](docs/operations.md) — backup, restore, maintenance
- [Evaluation](docs/evaluation.md) — honest test results and limitations

## Status and limitations

Experimental `v0.4.1-alpha`. Adapter code is MIT-licensed; the separately
maintained YantrikDB engine is Apache-2.0. Supported engine range:
`yantrikdb >=0.29,<0.31`; 0.29.0 and 0.30.0 have both been exercised with
the full test suite.

- **Platform scope:** POSIX only (Linux/macOS). Cross-process locking uses
  `fcntl.flock`; on Windows it is a documented no-op, so no cross-process
  exclusive-store, restore, or concurrent-writer guarantee is claimed there.
- **Pull-only reliability:** Muse has no comparable memory lifecycle hooks,
  no generic user MCP host for this use case, and its native Markdown memory
  cannot be fully replaced. Recall/write discipline is instruction-based and
  must be verified in actual use.
- **Quality scope:** tests are mostly synthetic; cross-language recall with
  the bundled embedder is a known weak spot (see `docs/evaluation.md`).
- **Not a 1.0 release:** see `docs/evaluation.md` and `docs/upstream-findings.md`
  for unverified areas and engine-side Open work.
