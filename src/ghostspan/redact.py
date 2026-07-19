"""Redaction. Default ON everywhere. Content only ever leaves this module
through redact_snippet(), and only when the caller has explicitly opted in
via --show-content / --content-in-file.
"""

from __future__ import annotations

import re

DEFAULT_MAX_CONTENT_CHARS = 200

_BUILTIN_PATTERNS = [
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),  # emails
    re.compile(r"\b(Bearer|bearer)\s+[A-Za-z0-9\-_.]+"),  # bearer tokens
    re.compile(r"\b[A-Za-z0-9_-]{20,}\b"),  # opaque long tokens/keys
    re.compile(r"\b\d{9,}\b"),  # long digit runs (phone/account/card-ish)
]


def compile_patterns(extra: tuple[str, ...] = ()) -> list[re.Pattern]:
    patterns = list(_BUILTIN_PATTERNS)
    for p in extra:
        patterns.append(re.compile(p))
    return patterns


def redact_snippet(
    text: str,
    patterns: list[re.Pattern],
    max_chars: int = DEFAULT_MAX_CONTENT_CHARS,
) -> str:
    if text is None:
        return ""
    out = text
    for pattern in patterns:
        out = pattern.sub("[REDACTED]", out)
    truncated = out[:max_chars]
    if len(out) > max_chars:
        truncated += "...[truncated]"
    return truncated
