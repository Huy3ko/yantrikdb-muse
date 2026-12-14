"""Secret scrubbing and runtime-message classification.

Personal memory must never become a credential store, and transient
runtime/notification text must never become personal knowledge.
"""
from __future__ import annotations

import re

_SECRET_PATTERNS = [
    # key=value style secrets
    re.compile(r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|password|passwd|secret|bearer)\b\s*[:=]\s*\S+"),
    # Telegram bot tokens: digits:35ish chars
    re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{30,}\b"),
    # OpenAI/Anthropic/GitHub style keys
    re.compile(r"\b(sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|xox[baprs]-[A-Za-z0-9-]{10,})\b"),
    # Long hex/base64 blobs that look like keys (40+ chars, mixed classes)
    re.compile(r"\b(?=[A-Za-z0-9+/=_-]*\d)(?=[A-Za-z0-9+/=_-]*[A-Za-z])[A-Za-z0-9+/=_-]{40,}\b"),
    # JWTs
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}\b"),
    # IBAN
    re.compile(r"\b[A-Z]{2}\d{2}(?:\s?\d{4}){3,}\s?\d{0,4}\b"),
]

_RUNTIME_MARKERS = (
    "[background message handoff]", "[proactive handoff]", "[subagent task]",
    "internal delivery event", "browser task handoff", "runtime:",
    "heartbeat", "cron job", "scheduled task fired", "notification:",
    "tool result", "system reminder", "<system-reminder",
)


def scrub_text(text: str) -> tuple[str, bool]:
    """Return (cleaned_text, was_scrubbed). Secrets are replaced, not stored."""
    cleaned = text
    for pattern in _SECRET_PATTERNS:
        cleaned = pattern.sub("[REDACTED]", cleaned)
    return cleaned, cleaned != text


def classify_runtime_message(text: str) -> bool:
    """True if the text looks like transient runtime/notification content."""
    lowered = text.strip().lower()
    return any(marker in lowered for marker in _RUNTIME_MARKERS)
