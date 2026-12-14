# Privacy and security

- **Secrets:** scrubbed before storage (token/key/password patterns, JWTs,
  IBANs, long key-like blobs). Scrubbing is defence-in-depth, not a licence
  to paste credentials into chat.
- **Runtime pollution:** handoff/notification/cron text is refused, so
  transient system messages never become personal knowledge.
- **Sensitivity tiers:** `normal`, `private` (recall only in direct
  conversation, `--no-private` for shared surfaces), `never_proactive`
  (never volunteered). Enforced by the adapter at recall time; engine-level
  enforcement is an upstream candidate.
- **Local-first:** store is a local file; no network after the one-time
  embedder download. Never commit the store or personal memories.
- **Concurrency:** one embedded engine instance per store. Do not open the
  same live database from multiple processes.
- **Failure honesty:** engine errors raise `MemoryUnavailable`; the agent
  must fall back to Markdown and tell the user memory is degraded.
