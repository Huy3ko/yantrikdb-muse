# Memory contract

The full contract ships as `skills/persistent-memory/SKILL.md`. Summary:

- Digest once per session (read-only); ask about conflicts before
  relying on facts. Hidden-conflict counts mean privacy tiers are
  involved — ask, don't pry via flags.
- Recall before answering personal questions. Defaults exclude
  `private`/`never_proactive`; include them only in direct conversation
  with the user, never on shared/proactive surfaces.
- Record durable facts in the same turn, as standalone sentences.
- Correct with a reason (`yantrikdb-muse correct <rid> ... --reason`);
  never record competing duplicates.
- Never store secrets, runtime text, or assistant assumptions as facts.
  Secret-bearing records are refused by the adapter.
- Never auto-resolve identity/personal conflicts.
- Weekly maintenance (`think()`); report only what matters; respect
  proactive limits.

Instructions alone are not proof: docs/evaluation.md records what was
actually tested, including the limits of instruction-following.
