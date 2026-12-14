---
name: persistent-memory
description: Cognitive long-term memory via YantrikDB for Muse personal agents. Recall before answering personal questions, record durable facts in the same turn, correct instead of overwrite, surface conflicts to the user.
---

# Persistent memory contract (YantrikDB Muse Adapter)

Muse memory is pull-based: YantrikDB only helps if you call it. Follow this
contract exactly.

## At session start
Run `yantrikdb-muse digest` once. If it reports conflicts, ask the user
about identity/personal facts before relying on either version.

## Recall before answering
Before answering questions about the user's life, people, preferences,
devices, commitments, projects or past decisions, run
`yantrikdb-muse recall "<question>"`. Combine with platform Markdown memory;
if they disagree, trust neither silently — check history/conflicts and ask.

## Record in the same turn
When the user states a durable fact (preference, person, relationship,
device, commitment, decision, change), record it immediately:
`yantrikdb-muse record "<standalone sentence>"`. Phrase it so it makes
sense without conversation context. Mark health/financial/intimate facts
`--sensitivity private`; facts that must never be volunteered
`--sensitivity never_proactive`.

## Correct, never duplicate
When a fact changes, correct the existing memory with a reason instead of
recording a competing one. History is preserved by the engine.

## Never store
Credentials, tokens, passwords; runtime/notification/handoff text;
assistant-generated assumptions as facts; transient small talk. The adapter
scrubs and refuses some of this — do not work around it.

## Conflicts
Never resolve identity or personal-information conflicts automatically.
Present both versions with dates and ask.

## Maintenance
Weekly `think()` via the maintenance script. Report only real conflicts or
stale facts; stay silent otherwise. Respect the proactive budget.
