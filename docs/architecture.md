# Architecture

## Layers

```text
Muse agent
  |- platform Markdown memory   (archive, fallback, always injected)
  |- memory contract skill      (standing instructions, pull discipline)
  '- yantrikdb-muse adapter     (this project)
       '- YantrikDB engine 0.29 (embedded, bundled embedder, local file)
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
- Idempotent ingestion via SHA-256 content hashes of the stored text,
  guarded by a store-level lock file so parallel CLI processes cannot
  create duplicates. Corrections go through `correct()` with a reason,
  never silent overwrite.

## Adapter responsibilities

One privacy policy gates every read path (recall, history, conflicts,
digest, export) with safe defaults; secret-bearing records are refused;
runtime-message refusal; sensitivity-aware deduplication; verified
backup/restore; clear `MemoryUnavailable` errors so the agent can degrade
to Markdown and say so. `digest()` is read-only; `think()` runs only in
maintenance or on explicit request.
