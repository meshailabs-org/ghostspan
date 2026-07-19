"""Redaction. Default ON everywhere. Content only ever leaves this module
through redact_snippet(), and only when the caller has explicitly opted in
via --show-content / --content-in-file.
"""

from __future__ import annotations

import re

DEFAULT_MAX_CONTENT_CHARS = 200

_BUILTIN_PATTERNS = [
    # Local part has no internal dot-ambiguity (no [\w.]+ overlap that lets
    # the backtracker try exponentially many split points against a
    # non-matching tail): a run of word/+/- chars, then zero or more single
    # dot-separated runs, same shape for the domain.
    re.compile(r"[\w+-]+(?:\.[\w+-]+)*@[\w-]+(?:\.[\w-]+)+"),  # emails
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
    # Hard cap BEFORE any pattern runs: regex cost scales with input length
    # (worst case catastrophically for a poorly shaped pattern), and this
    # snippet is only ever going to be truncated to max_chars anyway, so
    # there is no reason to ever run a pattern over more than a small,
    # bounded multiple of that.
    out = text[: max_chars * 10]
    for pattern in patterns:
        out = pattern.sub("[REDACTED]", out)
    truncated = out[:max_chars]
    if len(out) > max_chars:
        truncated += "...[truncated]"
    return truncated
