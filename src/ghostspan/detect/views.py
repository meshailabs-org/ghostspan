"""Build Generation / ToolCall typed views over a Span on demand. Never
stored on Trace -- detectors call these when they need the richer view."""

from __future__ import annotations

import json
from typing import Optional

from ghostspan.ingest.common import extract_content, normalize_finish_reasons, normalize_tokens, sha256_hex
from ghostspan.pricing import estimate_cost_usd
from ghostspan.schema import Generation, Span, ToolCall

_TOOL_CALL_FINISH_REASONS = frozenset({"tool_calls", "function_call"})


def generation_from_span(span: Span, price_map: Optional[dict] = None) -> Optional[Generation]:
    if not Generation.is_generation_span(span):
        return None
    input_tokens, output_tokens = normalize_tokens(span.attrs)
    finish_reasons = normalize_finish_reasons(span.attrs)
    input_text, output_text, _ = extract_content(span.attrs, span.events)
    req_model = span.attrs.get("gen_ai.request.model")
    resp_model = span.attrs.get("gen_ai.response.model")
    model = resp_model or req_model
    langfuse_cost = span.attrs.get("_langfuse.calculated_cost")
    if langfuse_cost is not None:
        cost_estimate: Optional[float] = float(langfuse_cost)
    else:
        cost_estimate = estimate_cost_usd(model, input_tokens, output_tokens, price_map)
    max_tokens = span.attrs.get("gen_ai.request.max_tokens")
    temperature = span.attrs.get("gen_ai.request.temperature")
    return Generation(
        span_id=span.span_id, trace_id=span.trace_id, system=span.attrs.get("gen_ai.system"),
        req_model=req_model, resp_model=resp_model, operation=span.attrs.get("gen_ai.operation.name"),
        input_tokens=input_tokens, output_tokens=output_tokens, finish_reasons=finish_reasons,
        max_tokens=int(max_tokens) if isinstance(max_tokens, (int, float)) else None,
        temperature=float(temperature) if isinstance(temperature, (int, float)) else None,
        input_hash=sha256_hex(input_text), output_hash=sha256_hex(output_text),
        input_text=input_text, output_text=output_text, cost_estimate=cost_estimate,
        status_code=span.status_code,
    )


def toolcall_from_span(span: Span) -> Optional[ToolCall]:
    if not ToolCall.is_tool_span(span):
        return None
    input_text, output_text, _ = extract_content(span.attrs, span.events)
    tool_name = span.attrs.get("gen_ai.tool.name") or span.name
    return ToolCall(
        span_id=span.span_id, trace_id=span.trace_id, tool_name=str(tool_name) if tool_name else None,
        args=input_text, output=output_text, status_code=span.status_code,
    )


def is_abandoned_tool_call_signal(finish_reasons: Optional[tuple]) -> bool:
    if not finish_reasons:
        return False
    return any(fr in _TOOL_CALL_FINISH_REASONS for fr in finish_reasons)


def is_structured_error_output(text: Optional[str]) -> bool:
    """Deterministic only: parses as a JSON error envelope, or contains a
    runtime traceback signature. Prose containing the word 'error' is
    explicitly NOT matched here."""
    if not text:
        return False
    if "Traceback (most recent call last)" in text:
        return True
    stripped = text.strip()
    if stripped.startswith("{"):
        try:
            parsed = json.loads(stripped)
        except (json.JSONDecodeError, ValueError):
            return False
        if isinstance(parsed, dict) and "error" in parsed:
            return isinstance(parsed["error"], (dict, str))
    return False
