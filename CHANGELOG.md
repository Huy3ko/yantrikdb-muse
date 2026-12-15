# Changelog

## v0.2.1-alpha (2026-12-14)

Blocker fixes from the joint Vela + Helper re-review (B1-B3), with
regression tests in tests/test_blockers.py.

- B1: credential detection is now layered and consistent — key-name
  detection including env-var style names (`DB_PASSWORD`,
  `OPENAI_API_KEY`, `client_secret`, bare `token:`/`credentials:`) plus
  value-shape detection, with prose false positives ("password is
  required", "secret: a recipe") excluded. Best-effort only; no
  detection guarantee is claimed in the docs.
- B2: restore holds the store lock, validates the backup is a
  YantrikDB store (schema check) before replacing, keeps `.bak` via
  the online backup API, cleans sidecars, rolls back on open failure,
  and stale handles refuse further use instead of silently losing
  writes or serving pre-rollback rows.
- B3: correct() duplicate guard; Markdown export ensure_ascii + split
  on \n (Unicode line separators round-trip); pending triggers fetched
  with limit=1000; backup(dest=live store) refused; flock errors raise
  MemoryUnavailable; recall over-fetch grows adaptively against dense
  private crowding; README/evaluation doc drift fixed.

## v0.2.0-alpha (2026-12-14)

Fixes from Vela's independent review (F1-F19), all with regression tests.

- Privacy: one policy on every read path (recall/history/conflicts/
  digest/export); `private` and `never_proactive` excluded by default
  with separate opt-ins; hidden conflicts/triggers counted, not shown.
- Secrets: secret-bearing records refused entirely, no fingerprint of
  unscrubbed text stored; recall queries and correction reasons scrubbed;
  `correct()` validation parity (runtime/empty refused).
- Markdown: exact round-trip (per-bullet sensitivity, JSON-encoded
  multi-line text, section-gated import); honest scope — snapshot export
  + additive import, no sync/write-through claims.
- Identity: correction updates content hash; dedup upgrades sensitivity;
  store lock file makes cross-process dedup safe.
- Digest is read-only and surfaces pending triggers; `think()` only in
  maintenance. Maintenance silent when clean, packaged entry point.
- Backup via SQLite online backup API + integrity check; restore
  verifies, keeps `.bak`, removes stale sidecars, atomic swap.
- CLI: correct/forget/history/backup/restore, `--db` anywhere, privacy
  flags. Recall over-fetches before filtering; limit >10 works.
- Scrubber: `password is X`, Bearer/Authorization, URL token params;
  commit-hash and heartbeat-prose false positives fixed.
- Engine pinned `yantrikdb>=0.29,<0.30`; all engine calls wrapped.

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
