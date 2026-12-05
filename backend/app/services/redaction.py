"""Secret redaction for monitoring events, broadcasts and dashboard data.

Log files are untrusted data: they may contain credentials that must never
reach a dashboard response or a WebSocket broadcast. Redaction is applied
to every externally visible string derived from log content.
"""

from __future__ import annotations

import re

_REDACTED = "***REDACTED***"

_PATTERNS: list[re.Pattern[str]] = [
    re.compile(
        r"(?i)\b(api[_-]?key|apikey|access[_-]?key|secret|password|passwd|pwd|token|private[_-]?key|client[_-]?secret)\b\s*[:=]\s*(\"[^\"]*\"|'[^']*'|\S+)"
    ),
    re.compile(r"(?i)\bAuthorization\s*:\s*(Bearer|Basic)\s+\S+"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{8,}"),
    re.compile(r"\bsk-[A-Za-z0-9\-_]{10,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{10,}"),
    re.compile(r"\bAKIA[0-9A-Z]{12,}"),
    re.compile(r"\beyJ[A-Za-z0-9._\-]{10,}"),
]


def redact_text(text: str | None, *, max_length: int = 2000) -> str:
    """Return *text* with likely secrets masked and length bounded."""
    if not text:
        return ""
    result = str(text)
    for pattern in _PATTERNS:
        if pattern.groups >= 2:
            result = pattern.sub(lambda m: f"{m.group(1)}={_REDACTED}", result)
        else:
            result = pattern.sub(_REDACTED, result)
    if len(result) > max_length:
        result = result[:max_length] + "…[truncated]"
    return result


def redact_payload(payload: dict) -> dict:
    """Shallow-copy a broadcast/API payload with string values redacted."""
    cleaned: dict = {}
    for key, value in payload.items():
        lowered = key.lower()
        if any(word in lowered for word in ("password", "secret", "token", "api_key", "apikey")):
            cleaned[key] = _REDACTED if value else value
        elif isinstance(value, str):
            cleaned[key] = redact_text(value)
        elif isinstance(value, dict):
            cleaned[key] = redact_payload(value)
        else:
            cleaned[key] = value
    return cleaned
