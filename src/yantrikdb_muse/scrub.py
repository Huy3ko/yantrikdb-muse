"""Secret scrubbing and runtime-message classification.

Personal memory must never become a credential store, and transient
runtime/notification text must never become personal knowledge.

Policy (v0.2): a record whose text contains a detected secret is refused
entirely rather than stored redacted, and no fingerprint/hash of the
unscrubbed text is ever persisted. Scrubbing is still applied to recall
queries and correction reasons, where refusing would break the operation
and the scrubbed form is what gets stored/logged.

Detection is layered and best-effort — it is NOT a guarantee that every
credential format is caught (see docs/privacy-and-security.md):

1. Key-name layer: assignments (`key=value`, `key: value`, `key is value`)
   whose key name denotes a credential, including env-var style names
   (`DB_PASSWORD`, `OPENAI_API_KEY`, `client_secret`, `apiKey`). The key
   is split into segments; a credential segment (password/secret/token/
   credential/auth/...) or an api/access/private+key combination marks
   it. Ordinary prose values ("password is required", "secret: a recipe")
   are excluded via a stopword check on the value.
2. Value-shape layer: known token prefixes (sk-, ghp_, xoxb-, AKIA...),
   bearer/Authorization headers, URL secret parameters, JWTs, Telegram
   bot tokens, PEM headers, IBANs, long mixed-class blobs.
"""
from __future__ import annotations

import re

# --- layer 1: credential key names ---------------------------------------
_CREDENTIAL_SEGMENTS = {
    "password", "passwd", "passphrase", "secret", "token", "credential",
    "credentials", "auth", "apikey", "accesstoken", "authtoken",
    "privatekey", "clientsecret",
}
_KEY_QUALIFIERS = {"api", "access", "private", "encryption", "signing",
                   "session", "refresh", "bearer"}
# Values that make an assignment ordinary prose, not a credential.
_VALUE_STOPWORDS = {
    "a", "an", "the", "my", "your", "his", "her", "their", "our", "this",
    "that", "it", "is", "not", "never", "always", "required", "wrong",
    "incorrect", "invalid", "expired", "changed", "reset", "forgotten",
    "unknown", "missing", "empty", "set", "stored", "protected",
    "encrypted", "hashed", "out", "in", "on", "see", "none", "null",
    "redacted", "[redacted]", "required.", "policy", "manager", "field",
    "prompt", "login", "authentication", "protection", "recovery",
}

_ASSIGNMENT = re.compile(
    r"""(?ix)
    (?<![\w.\-])                      # not mid-identifier
    (?P<quote>["']?)(?P<key>[A-Za-z][A-Za-z0-9_.\-]*)(?P=quote)
    \s*(?P<sep>:|=|\bis\b)\s*
    (?P<value>"[^"]*"|'[^']*'|\S+(?:[ \t]+\S+)*)
    """)


def _key_segments(key: str) -> list[str]:
    # Split snake/kebab/dot and camelCase: OPENAI_API_KEY, clientSecret.
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", key)
    return [s.lower() for s in re.split(r"[_\-.\s]+", spaced) if s]


def _is_credential_key(key: str) -> bool:
    segments = _key_segments(key)
    joined = "".join(segments)
    if joined in _CREDENTIAL_SEGMENTS:
        return True
    if any(s in _CREDENTIAL_SEGMENTS for s in segments):
        return True
    if "key" in segments and any(s in _KEY_QUALIFIERS for s in segments):
        return True
    # Concatenated forms: dbpassword, mysecret, apitoken.
    return joined.endswith(("password", "passwd", "passphrase", "secret",
                            "apikey", "accesstoken"))


def _value_is_credential(value: str) -> bool:
    v = value.strip().strip("\"'")
    if len(v) < 3:
        return False
    first = re.split(r"\s+", v)[0].strip(".,;:!?\"'()[]").lower()
    return first not in _VALUE_STOPWORDS


def _scrub_assignment(match: re.Match) -> str:
    if not _is_credential_key(match.group("key")):
        return match.group(0)
    if not _value_is_credential(match.group("value")):
        return match.group(0)
    # Redact the whole value tail: a multi-word secret must not leave its
    # remainder behind in a logged recall query (review B3).
    sep = match.group("sep")
    return f"{match.group('key')}{sep if sep in (':', '=') else ' is '} [REDACTED]"


# --- layer 2: credential value shapes ------------------------------------
_SHAPE_PATTERNS = [
    # Authorization header / bearer scheme
    re.compile(r"(?i)\bauthorization\s*:\s*(?:bearer|basic|token)\s+\S+"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    # URL query parameters carrying secrets: ?token=...&api_key=...
    re.compile(r"(?i)([?&](?:token|api[_-]?key|secret|password|auth)=)[^&\s]+"),
    # PEM private key header
    re.compile(r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----"),
    # Telegram bot tokens: digits:35ish chars
    re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{30,}\b"),
    # Known provider key prefixes
    re.compile(r"\b(sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|"
               r"github_pat_[A-Za-z0-9_]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|"
               r"AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{35})\b"),
    # JWTs
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}\b"),
    # IBAN
    re.compile(r"\b[A-Z]{2}\d{2}(?:\s?\d{4}){3,}\s?\d{0,4}\b"),
    # Long mixed-class blobs that look like keys (40+ chars). Pure hex is
    # excluded: commit hashes / SHA-256 digests are not secrets and were a
    # false positive in review F18. Trade-off documented in
    # docs/privacy-and-security.md.
    re.compile(r"\b(?=[A-Za-z0-9+/=_-]*\d)(?=[A-Za-z0-9+/=_-]*[A-Za-z])"
               r"(?![0-9a-fA-F]+\b)[A-Za-z0-9+/=_-]{40,}\b"),
]

_RUNTIME_BRACKETS = (
    "[background message handoff]", "[proactive handoff]", "[subagent task]",
    "[escaped: system-reminder",
)
# Label-style markers only at line start, so ordinary prose
# ("the heartbeat monitor was normal") is not refused (review F18).
_RUNTIME_LABELS = re.compile(
    r"(?im)^\s*(?:internal delivery event|browser task handoff|"
    r"system reminder|tool result|notification|heartbeat|runtime)\s*:")
_RUNTIME_PHRASES = re.compile(r"(?i)\b(?:cron job fired|scheduled task fired)\b")


def _scrub_assignments(text: str) -> str:
    """Iterative assignment scrubbing. A non-credential match must not
    consume a nested credential assignment: in "what is DB_PASSWORD=x"
    the first regex match is key=what/sep=is with the secret in its
    value tail, so we advance past the key and rescan instead of
    accepting the whole match unchanged."""
    out, pos = [], 0
    while True:
        match = _ASSIGNMENT.search(text, pos)
        if match is None:
            out.append(text[pos:])
            break
        replacement = _scrub_assignment(match)
        if replacement == match.group(0):
            # Not a credential: emit up to just past the key, rescan rest.
            end = match.start() + len(match.group("key")) + 1
            out.append(text[pos:end])
            pos = end
        else:
            out.append(text[pos:match.start()])
            out.append(replacement)
            pos = match.end()
    return "".join(out)


def scrub_text(text: str) -> tuple[str, bool]:
    """Return (cleaned_text, was_scrubbed). Secrets are replaced, not stored.
    Best-effort detection; see module docstring."""
    cleaned = _scrub_assignments(text)
    for pattern in _SHAPE_PATTERNS:
        if pattern.groups:  # URL-param pattern keeps "?token=" prefix
            cleaned = pattern.sub(r"\1[REDACTED]", cleaned)
        else:
            cleaned = pattern.sub("[REDACTED]", cleaned)
    return cleaned, cleaned != text


def contains_secret(text: str) -> bool:
    return scrub_text(text)[1]


def classify_runtime_message(text: str) -> bool:
    """True if the text looks like transient runtime/notification content."""
    lowered = text.strip().lower()
    if any(marker in lowered for marker in _RUNTIME_BRACKETS):
        return True
    return bool(_RUNTIME_LABELS.search(text) or _RUNTIME_PHRASES.search(text))
