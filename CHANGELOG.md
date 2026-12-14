# Changelog

## v0.1.0-alpha (2026-12-14)

First working build.

- Embedded YantrikDB 0.29 adapter: record, recall, correct (with revision
  history), forget, think, conflicts, digest, stats.
- Idempotent ingestion via content hashes; Markdown export/import sync.
- Secret scrubbing and runtime-message pollution refusal.
- Sensitivity tiers (`normal` / `private` / `never_proactive`) via metadata.
- Safe backup (close + copy db/WAL/SHM + reopen) and restore.
- Muse memory-contract skill, maintenance script, CLI.
- 14 synthetic-data tests; behavioural evaluation in docs/evaluation.md.
