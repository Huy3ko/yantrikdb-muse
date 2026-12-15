# Changelog

## v0.4.1-alpha (2026-12-15)
Acceptance-review P2 fixes (Vela + Helper, the acceptance review). No P0 blocker;
controlled productive use approved under the exclusive-store
contract.

- Derived rows: evidence decides sensitivity; an explicit tier on a
  consolidated row can no longer bypass evidence inheritance (it can
  only make the result stricter). Nested-consolidation depth cap and
  explicit-tier cases now tested.
- Restore: post-swap verification failure no longer leaks the
  restored handle registration; raw OSError/copy errors in
  backup/restore are wrapped as MemoryUnavailable.
- pending_triggers: store-wide triggers without source rids are
  omitted by design (counted hidden in digest) — documented.
- Lock test now proves in-flight recall/think block restore with a
  real barrier assertion instead of a vacuous tail.
- docs/upstream-findings.md corrected per acceptance review: no new
  engine defect confirmed; idempotency and schema leniency are
  intended contracts, embedder_identity does read meta, entity
  extraction is think-time, remaining items are feature/contract
  requests already tracked upstream.

## v0.4.0-alpha (2026-12-15)
Fixes for the independent Vela/Helper review of v0.3.1 (the acceptance review).
Personal store stays out of experimental use until their acceptance.

- F3 (P0) privacy of derived data: entities()/entity_profile() are
  filtered by source-record sensitivity (counts recomputed from
  visible records; hidden/forgotten entities do not surface);
  think()/pending_triggers()/digest()/conflicts() strip text-bearing
  fields (reason/shared_entities survive only for visible-source
  triggers; hidden triggers become redacted stubs); CLI think/entities/
  entity-profile gained the privacy flags. Engine-consolidated records
  (private text copied without sensitivity metadata) inherit the
  strictest tier of their evidence records.
- F4 (P0) lifecycle: dedup, idempotency and lifecycle separated.
  Fresh per-operation idempotency key (content-bound engine claim
  survived forget/correct and silently swallowed re-records);
  record-after-forget creates a new live record; provenance mismatch
  on dedup is reported (provenance_conflict), never silent; every
  write verified by read-back before success is reported.
- F6 (P0) SIGBUS: root-caused to the unserialised open/restore race
  with a fork-inherited WAL -shm mapping (old code: fork+restore
  4/8 child SIGBUS isolated, spawn 0/8, stdlib-backup-alone 0/6,
  barrier-serialised 0/12). Fix is the exclusive store contract
  below, not merely spawn; tests use spawn + deterministic barrier.
  stdlib sqlite3 never opens the live store/WAL anymore. Restore is
  consistently exclusive: it refuses while any MuseMemory handle is
  open on the target in any process (open-handle registry), because
  idle handles mmap the WAL -shm that restore must remove — a first
  fix without this still SIGBUSed 1/15 isolated runs.
- F1/F2 (P1) exclusive store contract: every operation (constructor,
  recall, think, writes, import, backup, restore, close) holds the
  cross-process lock on the canonical resolved path for its whole
  duration; symlink aliases share store and lock; backup destination
  compared on resolved paths; sidecar removal only under the lock.
- F5 (P1) strict restore validation: supported schema_version only
  (v56), complete embedder name/digest/dimension required and matched
  against target and restored store; unknown identity refused with
  target untouched, rollback to .bak on mismatch.
- F7 (P2) docs corrected: the concurrent-writer failure was not a
  timing flake; see docs/evaluation.md. Engine defects and unclear
  contracts documented in docs/upstream-findings.md.

## v0.3.1-alpha (2026-12-15)
- Maintenance: missing/corrupted store is an error (exit 2, nothing
  created); clean run silent; think() with personality derivation off.
- CLI: `entities` and `entity-profile` commands.
- Skill: provenance rules, backup/restore/archive guidance, honest
  pull-only limits.
- Docs: engine pin and 0.29 -> 0.30 migration corrected; real CLI
  runtime path verified in a clean venv (see docs/evaluation.md).
- Not 1.0.0-rc.1: pull reliability unproven over time, cross-language
  recall weak with bundled embedder, skill not in wheel, Windows lock
  is a no-op.

## v0.3.0-alpha (2026-12-15)

Engine 0.30 support, native engine guarantees, and merge of Vela's PR #1.

- Merge decision (project lead): v0.2.1-alpha (layered scrubber, inode
  stale-handle guard, 58 tests) was already on main when Vela's PR #1
  (independent B1/B2/B3 fixes on v0.2.0, 49 tests) was compared. Kept
  the v0.2.1 implementation as base; adopted from PR #1 what it lacked:
  `think(run_personality=False)`, embedder-dimension validation on
  restore, recall escalation to top_k=2000, and her regression tests
  (tests/test_engine_hardening.py). PR #1 closed with explanation;
  neither side's tests were lost.
- Engine 0.30.0 verified isolated (58/58); pin widened to
  `yantrikdb>=0.29,<0.31`.
- Native idempotency: record() uses the engine's idempotency claim
  (key from content hash of scrubbed stored text; credential records
  still refused entirely, no unscrubbed fingerprint). Store lock and
  hash index remain for sensitivity upgrades.
- Honest provenance: default source is `system`, not `user`; `user`
  only for verbatim user statements (adapter + CLI).
- Entities exposed: entities(), memory_entities() (privacy-gated),
  entity_profile(). Conflicts/consolidation/history/forget already
  native via think/digest/history/forget.
- Multilingual recall measured (see docs/evaluation.md): same-language
  Hit@1 10/10, cross-language 6/10 on both engines.
- Not adopted / unsupported: personality derivation (off), beliefs,
  feedback labels, artificial confidence — engine surfaces exist but
  are not reliable Muse-facing features yet (#356); explicitly off.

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
