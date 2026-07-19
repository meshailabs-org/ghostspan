"""Shared normalization helpers for the OTLP and Langfuse parsers. Every
helper degrades gracefully: missing input returns None, never a guessed
value (a missing attribute never becomes an assumed value)."""

from __future__ import annotations

import hashlib
from typing import Any, Optional

from ghostspan.schema import StatusCode

# Both generations of the OTel gen_ai token attribute names.
_INPUT_TOKEN_KEYS = ("gen_ai.usage.input_tokens", "gen_ai.usage.prompt_tokens")
_OUTPUT_TOKEN_KEYS = ("gen_ai.usage.output_tokens", "gen_ai.usage.completion_tokens")

# Content capture isn't rigidly standardized across exporters; these are the
# common conventions, checked in order.
_INPUT_CONTENT_KEYS = ("gen_ai.prompt", "gen_ai.input.messages")
_OUTPUT_CONTENT_KEYS = ("gen_ai.completion", "gen_ai.output.messages")
_CONTENT_EVENT_NAMES = {"gen_ai.content.prompt", "gen_ai.content.completion"}


def first_present(attrs: dict, keys: tuple[str, ...]) -> Optional[Any]:
    for k in keys:
        if k in attrs and attrs[k] is not None:
            return attrs[k]
    return None


def normalize_tokens(attrs: dict) -> tuple[Optional[int], Optional[int]]:
    inp = first_present(attrs, _INPUT_TOKEN_KEYS)
    out = first_present(attrs, _OUTPUT_TOKEN_KEYS)
    inp = int(inp) if isinstance(inp, (int, float)) else None
    out = int(out) if isinstance(out, (int, float)) else None
    return inp, out


def normalize_finish_reasons(attrs: dict) -> Optional[tuple[str, ...]]:
    raw = attrs.get("gen_ai.response.finish_reasons")
    if raw is None:
        return None
    if isinstance(raw, str):
        return (raw,)
    if isinstance(raw, (list, tuple)):
        return tuple(str(r) for r in raw)
    return None


def extract_content(attrs: dict, events: tuple) -> tuple[Optional[str], Optional[str], bool]:
    """Best-effort (input_text, output_text, content_present)."""
    input_text = first_present(attrs, _INPUT_CONTENT_KEYS)
    output_text = first_present(attrs, _OUTPUT_CONTENT_KEYS)
    for e in events:
        if e.name in _CONTENT_EVENT_NAMES:
            if "gen_ai.prompt" in e.attrs and input_text is None:
                input_text = e.attrs["gen_ai.prompt"]
            if "gen_ai.completion" in e.attrs and output_text is None:
                output_text = e.attrs["gen_ai.completion"]
    present = input_text is not None or output_text is not None
    input_text = str(input_text) if input_text is not None else None
    output_text = str(output_text) if output_text is not None else None
    return input_text, output_text, present


def sha256_hex(text: Optional[str]) -> Optional[str]:
    if text is None:
        return None
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def coerce_status_code(value: Any) -> StatusCode:
    """OTLP status.code is 0/1/2 (UNSET/OK/ERROR) or the string form."""
    if isinstance(value, bool):
        return StatusCode.UNSET
    if isinstance(value, int):
        return {0: StatusCode.UNSET, 1: StatusCode.OK, 2: StatusCode.ERROR}.get(value, StatusCode.UNSET)
    if isinstance(value, str):
        try:
            return StatusCode(value.upper().removeprefix("STATUS_CODE_"))
        except ValueError:
            return StatusCode.UNSET
    return StatusCode.UNSET


def to_ns(value: Any) -> int:
    """Coerce a unix-nano timestamp (int, float, or numeric string) to int."""
    if value is None:
        return 0
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0
