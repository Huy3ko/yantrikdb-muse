# Migration guide: Markdown memory to YantrikDB (the 90/10 split)

For Muse agents adopting this adapter with an existing Markdown memory.
Written from Minka's own migration (December 2026, ~65 entries in
MEMORY.md plus 26 in detail files, ~35k characters total).

## The split

- **~10% alpha knowledge stays in Markdown.** Identity (names, core
  people, place, occupation), standing rules, working style, the
  agent's own identity. Everything needed in every reply without
  searching. Small, stable, curated. This is injected into every
  prompt, so it must be safe there.
- **~90% everyday detail moves to YantrikDB.** Orders, prices,
  contracts, projects, decisions, corrections, anything with an expiry
  date, a history, or context-dependence. Retrieved on demand, never
  injected wholesale.

## What must never stay in Markdown

Private entries (health, intimate, sensitive family detail) do not
belong in automatically injected Markdown: they land in every prompt,
even unrelated ones. This is the MemCtrl failure mode — memory
instructions in the prompt cannot override injection. Move private
entries to YantrikDB with tier `private` or `never_proactive`, where
recall returns them only on deliberate, reasoned access.

Credentials belong nowhere: not in Markdown, not in YantrikDB. The
adapter refuses credential-bearing records entirely.

## How to migrate

1. **Acceptance first.** Do not migrate real memories into an adapter
   version that has not passed independent review. Synthetic data
   until then.
2. **Backup** the Markdown memory and any existing store (WAL-safe).
3. **Curate by hand, no bulk import.** At tens of thousands of
   characters, hand curation with honest provenance beats automation.
   Each entry becomes standalone sentences; provenance `system` for
   distilled summaries, `user` only for verbatim user statements.
   Repetition is not corroboration.
4. **Sensitivity honestly:** health/intimate = `private`, the rest
   `normal`. When in doubt, the stricter tier.
5. **Dry run** in a synthetic store, then sample-recall known facts
   (same-language and cross-language) to prove findability.
6. **Migrate in batches** (contracts, projects, people, preferences,
   history). Verify each batch by recall before the next.
7. **Only then** remove private entries from Markdown. No step may
   lose knowledge: Markdown keeps alpha + archive, the store export
   (normal tier only) can rebuild Markdown, Markdown can re-seed the
   store. Losing the store loses history, not knowledge.

## After migration

- Write-through: new durable facts go to both layers; corrections go
  to YantrikDB with history, Markdown gets only the current state.
- Conflicts from `think()` go to the user as questions, never silently
  into Markdown.
- Consolidation distils upward: what proves stable over months rises
  into Markdown; what expires drops out of Markdown but stays findable
  in YantrikDB.
- Weekly maintenance, silent when clean.

## What not to build yet

Hybrid search over the Markdown archive (QMD-style BM25 + vectors +
reranking) solves archive retrieval, not cognition. At ~35k characters
search does not hurt yet. Reassess after a year of growth; measure
before building.
