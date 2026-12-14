# Architecture

## Layers

```text
Muse agent
  |- platform Markdown memory   (archive, fallback, always injected)
  |- memory contract skill      (standing instructions, pull discipline)
  '- yantrikdb-muse adapter     (this project)
       '- YantrikDB engine 0.29 (embedded, bundled embedder, local file)
```

No server, no cloud, no LLM extraction pipeline. The advantage over
Mem0/Hindsight/Honcho is local, deterministic, zero marginal cost; an
adapter that added API calls would destroy that.

## Ownership model

- **Markdown** owns concise, immediately accessible context and the
  portable export. It is the backup: if the store is lost, facts can be
  re-imported from Markdown (cognitive state — graph, decay, scores —
  cannot; we do not claim otherwise).
- **YantrikDB** owns structured, historical, searchable knowledge:
  corrections with revision history, conflict detection, consolidation,
  relevance explanations.
- Write-through: durable facts go to both. Idempotent ingestion via
  SHA-256 content hashes in metadata prevents duplicates and sync loops.
  Corrections go through `correct()` with a reason, never silent overwrite.

## Adapter responsibilities

Secret scrubbing, runtime-message refusal, sensitivity tiers enforced at
recall time, deduplication, safe backup (WAL-aware), clear
`MemoryUnavailable` errors so the agent can degrade to Markdown and say so.
