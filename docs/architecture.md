# Architecture

## Layers

```text
Muse agent
  |- platform Markdown memory   (archive, fallback, always injected)
  |- memory contract skill      (standing instructions, pull discipline)
  '- yantrikdb-muse adapter     (this project)
       '- YantrikDB engine 0.29-0.30 (pinned >=0.29,<0.31; embedded, bundled embedder, local file)
```

No server, no cloud, no LLM extraction pipeline.

## Ownership model

- **Markdown** is a portable snapshot archive: `export_markdown()` writes
  visible facts (normal tier by default), `import_markdown()` additively
  re-imports a snapshot. It is **not synchronisation**: edits or deletions
  in Markdown do not propagate, and nothing writes through to the
  platform's Markdown memory. Cognitive state (graph, decay, scores,
  history) is not captured.
- **YantrikDB** owns structured, historical, searchable knowledge:
  corrections with revision history, conflict detection, consolidation,
  relevance explanations.
- Dedup, idempotency and lifecycle are separate guarantees: same live
  content deduplicates via SHA-256 content hash under the exclusive
  store lock; each write uses a fresh per-operation idempotency key
  (a content-bound engine claim survives forget/correct and silently
  swallows re-records — see docs/upstream-findings.md);
  record-after-forget creates a new live record. Every write is
  verified by reading the row back. Corrections go through
  `correct()` with a reason, never silent overwrite.
- Exclusive store contract: every operation holds the cross-process
  lock on the canonical store path for its whole duration, restore
  included. stdlib sqlite3 never opens the live store/WAL.

## Adapter responsibilities

One privacy policy gates every read path (recall, history, conflicts,
digest, export, entities, entity profiles, think output — derived
data filtered by source-record sensitivity) with safe defaults; secret-bearing records are refused;
runtime-message refusal; sensitivity-aware deduplication; verified
backup/restore; clear `MemoryUnavailable` errors so the agent can degrade
to Markdown and say so. `digest()` is read-only; `think()` runs only in
maintenance or on explicit request.
