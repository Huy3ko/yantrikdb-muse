# Evaluation

## v0.1.0-alpha (2026-12-14)

Environment: Muse agent VM, Python 3.12, yantrikdb 0.29.0 embedded,
bundled potion embedder, synthetic data only.

## Automated tests

14 tests, all passing (`python -m pytest -q`, ~99 s — most of it engine
startup per test store):

- remember/recall in English and German
- duplicate ingestion prevented (content-hash dedup)
- correction preserves revision history; recall returns corrected fact
- genuine contradiction surfaces via think() trigger/conflicts
- compatible facts produce no false contradiction
- runtime/notification text refused; secrets scrubbed before storage
- sensitivity tiers enforced at recall (v0.1; all paths since v0.2)
- restart persistence; backup/restore; Markdown snapshot idempotent
- digest/stats; unavailable-engine raises `MemoryUnavailable`

## Behavioural check

Five synthetic personal facts (EN + DE), five questions:
**top-1 recall 5/5**, scores 0.44–0.50. Store open ~7 s cold (embedder
load); think() ~0.01 s on a small store.

## Honest limitations

- **Conflict triggering is context-sensitive.** In an isolated two-fact
  store the Berlin/Munich contradiction triggered reliably; in the larger
  evaluation store the same pair produced no trigger in that run
  (consolidation/scoring state differs). Treat think() as a signal, not a
  guarantee; the contract therefore also tells the agent to compare
  Markdown vs. recall and ask on disagreement.
- **Pull-based reliability is instruction-dependent.** No hooks exist in
  Muse; if the agent skips recall, YantrikDB cannot help. The digest
  ritual and imperative contract mitigate, not eliminate, this.
- **Cold start ~7 s** per process (embedder load) makes per-call CLI use
  sluggish; a long-lived process or service would help.
- **Markdown export is lossy**: facts and sensitivity survive; graph,
  decay, scores and history do not. It is an archive, not a full restore.
- **Embedder identity**: an earlier draft claimed it returns `None`
  with the bundled embedder; independent review showed it returns
  name/digest/dim in 0.29.0. Claim corrected in v0.2.
- German recall worked with the bundled embedder on short facts, but no
  systematic German benchmark exists yet; multilingual embedder comparison
  is future work.

## vs. plain Markdown memory

Markdown wins on availability (always injected, zero calls). YantrikDB
wins on contradiction surfacing, correction history, scored/explained
recall, and structured maintenance. The adapter keeps both; neither alone
is the whole answer on this platform.

## v0.2.0-alpha (2026-12-14, after independent review)

Vela's independent review reproduced 19 findings (F1-F19) against
v0.1.0-alpha; all were confirmed and fixed, each with a regression test
in `tests/test_regressions.py`: privacy policy on every read path with
separate `never_proactive` semantics, scrubbed recall queries/correction
reasons, validation parity in `correct()`, exact Markdown round-trip
(tiers + multi-line, section-gated import), honest snapshot scope instead
of claimed sync, correction hash update, sensitivity-aware dedup,
lock-file cross-process dedup, read-only digest surfacing pending
triggers, verified atomic backup/restore, full CLI, silent maintenance,
recall over-fetch, scrubber precision, and refusal of secret-bearing
records (no fingerprint of unscrubbed text is stored). Engine range
pinned `>=0.29,<0.30`; all engine calls wrapped.

Still not verified: live Muse runtime behaviour of the contract
(skill loading, agent discipline) — that can only be observed in use.

## v0.2.1-alpha (2026-12-14, joint re-review blockers B1-B3)

- Credential detection is layered (key-name incl. env-var style +
  value shapes) and best-effort; no detection guarantee is claimed.
- Restore holds the store lock, validates the backup schema, keeps
  `.bak` via the online backup API, and stale handles refuse further
  use instead of silently losing writes.
- Regression tests: tests/test_blockers.py (env-var secrets on
  record/recall/reason paths, plain-SQLite restore refusal, concurrent
  writer during restore, stale handle, duplicate correction, Unicode
  line separators, recall crowding).

## v0.3.0-alpha (2026-12-15)

- Engine 0.30.0 verified in an isolated venv: full suite 58/58 passed
  (360 s); pin widened to `yantrikdb>=0.29,<0.31`.
- Multilingual synthetic recall (10 facts DE/EN, bundled embedder):
  same-language Hit@1 10/10, Hit@5 10/10; cross-language Hit@1 6/10,
  Hit@5 7/10 — identical on 0.29.0 and 0.30.0. Cross-language recall
  is the weak spot of the bundled embedder; no tuning claim made.
- Native idempotency claim, honest provenance (`system` default),
  entity exposure, and `run_personality=False` adopted; see CHANGELOG.

## v0.3.1-alpha (2026-12-15, phase 2)

- Maintenance error paths: missing store exits 2 and creates nothing
  (previously an empty store was silently initialised); corrupted store
  exits 2 with the error on stderr; clean store stays silent.
- CLI gained `entities` / `entity-profile` (native engine surface).
- Real runtime path, clean venv: `pip install .` installed adapter +
  engine 0.30.0, both console scripts present. CLI end-to-end against a
  synthetic store: record (normal + private), recall (private excluded,
  why_retrieved present), correct + history, read-only digest, export
  (normal tier only), import into a fresh store, backup, forget,
  restore (record back), maintenance exit 0 silent, missing-store
  maintenance exit 2. All behaved as documented.
- Not a release candidate yet: pull-only reliability still depends on
  agent discipline (unproven over weeks of real use), cross-language
  recall Hit@1 6/10 with the bundled embedder, skill ships as a folder
  copy (not in the wheel), Windows store lock is a no-op. Hence
  0.3.1-alpha, not 1.0.0-rc.1.
- Suite on engine 0.29.0: 84 passed, 1 failed. CORRECTION
  (2026-12-15, Vela/Helper review): calling the concurrent-writer
  failure a "timing flake" was wrong. Isolated, it failed 11/15 runs
  on both engines with child SIGBUS. A one-off green full-suite run
  is not release evidence. See v0.4.0-alpha below.

## v0.4.0-alpha (2026-12-15, Vela/Helper review fixes)

- SIGBUS root-cause isolation (engine 0.29.0, synthetic stores):
  old code fork+restore without barrier 4/8 child SIGBUS; spawn 0/8;
  stdlib-sqlite backup against live WAL with spawn writer 0/6;
  barrier-serialised fork/spawn 0/12. Conclusion: unserialised
  constructor-open vs restore sidecar swap with fork-inherited WAL
  -shm mapping, not stdlib backup alone and not a timing flake.
  New exclusive contract: fork+restore 0/8 crashes in that probe,
  but the isolated concurrent test still SIGBUSed 1/15 — idle open
  handles (parent + writer) mmap the -shm restore deletes. Restore
  now refuses with any open handle (registry across processes);
  concurrent test asserts refusal, writer completion, then restore.
- Regression tests: tests/test_review_v031.py (20 tests: F3 derived
  privacy incl. consolidation tier inheritance, F4 lifecycle, F1/F2
  lock contract and aliases, F5 identity validation matrix).
- Suite (final code): 105 passed on engine 0.29.0 and 105 passed
  on engine 0.30.0.
- Isolated concurrent-writer loop: lock-only fix 14/15 (one SIGBUS);
  after exclusive-restore refusal 44/45 across three 15-run loops
  (one SIGBUS in the first loop, then 15/15 and 15/15). The residual
  crash is not hidden: multi-process engine handles around WAL
  sidecars remain an upstream hazard (docs/upstream-findings.md).
  Explicit handle close was added to CLI/maintenance/test writers.
- Still unverified: live Muse runtime behaviour; acceptance by
  Vela/Helper pending. Live-store deployment remains paused pending publication checks.

## v0.4.1-alpha (2026-12-15, publication cleanup)

- No new features. Acceptance-review P2 fixes from the Vela/Helper review
  (test-objective guard, long/blank trigger text, restore error shape,
  cross-version test parity) plus publication hygiene: neutral own artwork
  replacing unverified brand assets, pure MIT `LICENSE` (engine remains
  Apache-2.0 separately), neutralized personal test names, expanded
  `.gitignore`, and an explicit POSIX-only lock contract (Windows no-op).
- **Test result:** `107 passed` on engine **0.29.0** and `107 passed` on
  engine **0.30.0** (full suite, synthetic stores, `python -m pytest -q`).
  A fresh-clone clean-venv install is verified in the publication audit
  accompanying this release.
