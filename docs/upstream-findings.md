# Upstream findings for Vela / YantrikDB maintainers

Engine defects and unclear API contracts found while fixing the
Vela/Helper v0.3.1 review (2026-12-15). Verified on engine 0.29.0 and
0.30.0 with isolated synthetic stores. The adapter works around each
item; none of these workarounds should have to exist.

## 1. Idempotency claim survives forget/correct and silently swallows writes (P0)

`record(text, idempotency_key=K)` → rid A; `forget(A)`;
`record(text, idempotency_key=K)` returns rid A again, but the store
has 0 live rows. Same after `correct(A, new_text)`:
re-recording the old text with the same key returns A's rid while the
row holds the corrected text.

The claim apparently binds to the rid forever, regardless of
tombstone/revision state, and the API gives no signal that nothing
was written (no `deduplicated` flag, no error). A caller that binds
the key to content — the natural reading of "idempotency key" — loses
writes silently.

Adapter workaround: fresh per-operation key + hash-index dedup under
lock + read-back verification of every write.

Ask: define the contract. Options: claim expires on forget; claim
scoped to (key, payload hash) with conflict error on mismatch;
return a status distinguishing created / deduplicated / tombstoned.

## 2. Derived data has no sensitivity/provenance contract (P0 for hosts)

- `search_entities` / `entity_profile` return entity names, mention
  counts, domains and timestamps derived from *all* records,
  including ones a host considers private, and entity rows survive
  `forget()` of their only source record.
- `think()` triggers embed source record text verbatim
  (`context.text_a/text_b/snippet_a/snippet_b`, entity name in
  `reason`); `get_pending_triggers` persists and returns the same.
  `get_conflicts` `detection_reason` embeds record values.

A host with sensitivity tiers cannot surface any of these without
re-deriving visibility itself. Adapter workaround: recompute entity
visibility from live visible records, strip text-bearing fields,
redact triggers whose sources are hidden.

Ask: sensitivity/surface scoping in the engine, or at minimum a
redacted trigger/conflict form (ids + type + similarity, no text)
and entity garbage collection / visibility tied to live mentions.

## 3. No public backup/checkpoint API; foreign-sqlite WAL hazard (P0/P1)

There is no engine backup, checkpoint or export-single-file API.
Hosts must either copy db+wal+shm files or use a second SQLite
library against the live WAL. The latter is a reproducible SIGBUS
in our concurrent restore test (11/15 isolated failures, both
engines; crash in stdlib `sqlite3` `src.backup()` during restore
while another process writes via the engine; cf. engine #225 on two
SQLite libraries unlinking `-shm`/`-wal`).

Adapter workaround: exclusive lock for every operation; byte-snapshot
store files under the lock; run the online-backup API only against
the snapshot copy; never stdlib-sqlite against the live store.

Ask: native `backup(path)` / `checkpoint()` API, and a documented
contract for external file copies (when is db+wal+shm copy safe?).

## 4. Restore/open accepts foreign schema and embedder identity silently

A store with `meta.schema_version='999'` opens and stays 999;
missing `schema_version` is rewritten to 56; `embedder_name` /
`embedder_dim` tampering is accepted. `embedder_identity()` reports
the bundled embedder regardless of what meta claims, so a host
cannot detect mismatch from the API alone without reading meta
itself (which requires the foreign-sqlite access of item 3).

Adapter workaround: strict meta validation on snapshot copies
(schema whitelist, complete embedder name/digest/dim, identity match
against target and against the opened restored store, rollback on
mismatch).

Ask: open-time validation with explicit errors for unsupported
schema / embedder mismatch, or a documented migration policy.

## 5. Smaller contract questions

- `recall_text` side effects: review probe showed no persistent
  counter/demand writes for this API on 0.29/0.30, contradicting
  earlier demand-log assumptions. Which recall entry points write,
  and is there a guaranteed read-only form (`skip_reinforce`)?
- `get_pending_triggers(limit=10)` default silently truncates; no
  total count or pagination cursor.
- Entity extraction timing: entities appear on write in our probes,
  docs elsewhere imply maintenance-time extraction. Which is
  contractual?
- `forget()` return value for unknown/already-forgotten rids, and
  whether derived rows (entities, triggers, conflicts) are cleaned
  up or intentionally retained.
