# Changelog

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
