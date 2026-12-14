# Muse integration: confirmed capabilities

Verified hands-on inside a Muse agent environment (2026-12-14):

| Capability | Available | Notes |
|---|---|---|
| Standing instructions | yes | skill + instruction blocks |
| Agent Skills | yes | `skills/persistent-memory/` |
| Native Markdown memory | yes | platform-owned, cannot be replaced |
| Local Python execution | yes | embedded engine runs in-process |
| Scheduled tasks | yes | cron-style jobs for maintenance |
| Persistent workspace files | yes | store lives in workspace/home |
| MCP tools | partial | connectors exist; no generic user MCP host assumed |
| Conversation lifecycle hooks | **no** | no prefetch/sync/pre-compression |
| Session-init injection from adapter | **no** | digest is an explicit ritual |
| Background maintenance | via schedule | not automatic |

Consequence: strictly pull-based design. Reliability comes from the memory
contract (imperative instructions) plus the one-call `digest`, not from
pretending hooks exist. Distinguish always: native platform capability vs.
adapter capability vs. instruction-based behaviour.
