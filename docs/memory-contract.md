# Memory contract

The full contract ships as `skills/persistent-memory/SKILL.md`. Summary:

- Digest once per session; ask about conflicts before relying on facts.
- Recall before answering personal questions.
- Record durable facts in the same turn, as standalone sentences.
- Correct with a reason; never record competing duplicates.
- Never store secrets, runtime text, or assistant assumptions as facts.
- Never auto-resolve identity/personal conflicts.
- Weekly think(); report only what matters; respect proactive limits.

Instructions alone are not proof: docs/evaluation.md records what was
actually tested, including the limits of instruction-following.
