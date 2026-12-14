# Evaluation (v0.1.0-alpha, 2026-12-14)

Environment: Muse agent VM, Python 3.12, yantrikdb 0.29.0 embedded,
bundled potion embedder, synthetic data only.

## Automated tests

14 tests, all passing (`python -m pytest -q`, ~99 s — most of it engine
startup per test store):

- remember/recall in English and German
- duplicate ingestion prevented (content-hash dedup)
- correction preserves revision history; recall returns corrected fact
- genuine contradiction surfaces via think() trigger/conflicts
- compatible facts produce no false contradiction
- runtime/notification text refused; secrets scrubbed before storage
- sensitivity tiers enforced at recall (`--no-private`)
- restart persistence; backup/restore; Markdown sync idempotent
- digest/stats; unavailable-engine raises `MemoryUnavailable`

## Behavioural check

Five synthetic personal facts (EN + DE), five questions:
**top-1 recall 5/5**, scores 0.44–0.50. Store open ~7 s cold (embedder
load); think() ~0.01 s on a small store.

## Honest limitations

- **Conflict triggering is context-sensitive.** In an isolated two-fact
  store the Berlin/Munich contradiction triggered reliably; in the larger
  evaluation store the same pair produced no trigger in that run
  (consolidation/scoring state differs). Treat think() as a signal, not a
  guarantee; the contract therefore also tells the agent to compare
  Markdown vs. recall and ask on disagreement.
- **Pull-based reliability is instruction-dependent.** No hooks exist in
  Muse; if the agent skips recall, YantrikDB cannot help. The digest
  ritual and imperative contract mitigate, not eliminate, this.
- **Cold start ~7 s** per process (embedder load) makes per-call CLI use
  sluggish; a long-lived process or service would help.
- **Markdown export is lossy**: facts and sensitivity survive; graph,
  decay, scores and history do not. It is an archive, not a full restore.
- **Embedder identity** returns `None` with the bundled embedder in
  0.29.0, weakening health checks.
- German recall worked with the bundled embedder on short facts, but no
  systematic German benchmark exists yet; multilingual embedder comparison
  is future work.

## vs. plain Markdown memory

Markdown wins on availability (always injected, zero calls). YantrikDB
wins on contradiction surfacing, correction history, scored/explained
recall, and structured maintenance. The adapter keeps both; neither alone
is the whole answer on this platform.
