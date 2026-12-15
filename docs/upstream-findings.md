# Upstream findings for Vela / YantrikDB maintainers

Corrected after the Vela/Helper acceptance review of v0.4.0-alpha
(2026-12-15, acceptance review). **No genuinely new engine defect was
confirmed.** Items below are contract clarifications and
feature requests, most already tracked upstream. The adapter works
around each; none of the workarounds should have to exist.

## 1. Idempotency claims are immutable — intended contract, not a defect

Engine `idempotency.rs` explicitly documents: claims are immutable,
`forget()` deliberately does not clean them, retrying the same key
returns the tombstoned rid, and re-recording forgotten content uses
a **new key**. The old Muse content-hash persistent key was an
adapter misuse; v0.4 fixed it with fresh per-operation keys, hash
dedup under lock, and read-back verification.

Remaining ask is contract/UX only: an optional status field
(created / deduplicated / tombstoned) would make the contract
harder to misuse.

## 2. Derived data has no sensitivity contract — host feature request

The engine has no sensitivity-tier concept; raw entity/trigger/
conflict surfaces are its contract, not a defect:

- `search_entities` / `entity_profile` return names, counts, domains
  and timestamps derived from all records; entity rows survive
  `forget()` of their only source record.
- `think()` triggers embed source record text verbatim
  (`context.text_a/text_b/snippet_a/snippet_b`, entity name in
  `reason`); `get_pending_triggers` persists and returns the same.
  `get_conflicts` `detection_reason` embeds record values.
- Consolidation summaries copy source text without sensitivity
  metadata (hosts must inherit tiers from `evidence_ids` /
  `consolidated_from` themselves).

Ask: a redacted trigger/conflict form (ids + type + similarity, no
text), visibility/redaction hooks, and entity cleanup on forget.
Overlaps open #88 and research #356.

## 3. No public backup/checkpoint API — feature request; SIGBUS already tracked

There is no engine backup, checkpoint or export-single-file API.
Hosts must copy db+wal+shm files or use a second SQLite library
against the live WAL. The foreign-SQLite/SIGBUS hazard is already
tracked by #225/#345/#429/#372 — not new. The old adapter's
stdlib-on-live-WAL use was an adapter error, fixed in v0.4
(exclusive lock, byte-snapshot under lock, online-backup only on
copies, restore refuses open handles). Optionally cite the Muse
reproduction (11/15 isolated SIGBUS pre-fix, 30/30 clean per engine
post-fix) in #429.

Ask: native `backup(path)` / `checkpoint()` API and a documented
contract for external file copies.

## 4. Schema/embedder open leniency — largely intentional engine policy

- `schema_version='999'` acceptance is intentional MAX-stamp
  behavior (engine migration tests assert open must not rewind a
  future stamp); missing-version leniency is documented engine
  policy. Not a defect. The adapter's strict whitelist on restore
  is a legitimate host choice.
- `embedder_identity()` **does read meta** (verified 0.29/0.30:
  tampered `embedder_name='other-model'` is reported as such). An
  earlier claim to the contrary was wrong and is retracted.
- Remaining ask is policy/feature: optional open-time validation
  with explicit errors for unsupported schema / embedder mismatch
  (compare #117/#317/#406).

## 5. Smaller contract questions

- `recall_text`: demand rows are logged for **miss** queries
  (`recall_demand`); hit probes showed no access_count /
  recall_impressions change. Open question: which queries log
  demand, and does any recall entry point reinforce? A guaranteed
  read-only form (`skip_reinforce`) would settle it.
- `get_pending_triggers(limit=10)` default silently truncates; no
  total count or pagination cursor.
- Entity extraction is **maintenance/think-time**: probes on 0.29
  and 0.30 show `memory_entities`/`entities` empty after `record`,
  populated only after `think()`. (An earlier claim of write-time
  extraction was wrong.)
- `forget()` return value for unknown/already-forgotten rids, and
  whether derived rows (entities, triggers, conflicts) are cleaned
  up or intentionally retained.
