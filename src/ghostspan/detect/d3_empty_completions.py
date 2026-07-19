"""D3: empty / structured-error completions. HIGH tier. Empty: operation in
{chat, text_completion}, output_tokens==0, no tool_calls/function_call
finish_reason, status not ERROR; missing output_tokens exits the
denominator rather than counting as pass or fail. Structured-error
sub-signal is deterministic only (JSON error envelope or a traceback
signature); prose containing the word "error" is never matched."""

from __future__ import annotations

from ghostspan.detect.base import DetectorResult, Example, Finding, Status, Tier, group_by
from ghostspan.detect.views import generation_from_span, is_abandoned_tool_call_signal, is_structured_error_output
from ghostspan.schema import StatusCode, TraceSet

DETECTOR_ID = "D3"
NAME = "Empty / structured-error completions"

_TARGET_OPERATIONS = frozenset({"chat", "text_completion"})


def run(traces: TraceSet) -> DetectorResult:
    candidates = []
    for span in traces.all_spans():
        gen = generation_from_span(span)
        if gen is None or gen.operation not in _TARGET_OPERATIONS:
            continue
        if gen.status_code == StatusCode.ERROR:
            continue
        candidates.append(gen)

    denominator = sum(1 for g in candidates if g.output_tokens is not None)
    if denominator == 0:
        return DetectorResult(
            DETECTOR_ID, NAME, Status.SKIPPED, 0,
            "no chat/text_completion generations report output_tokens in this dataset",
        )

    empty = [
        g for g in candidates
        if g.output_tokens == 0 and not is_abandoned_tool_call_signal(g.finish_reasons)
    ]

    findings = []
    if empty:
        groups = group_by(empty, lambda g: (g.model, g.operation))
        for (model, operation), members in groups.items():
            group_total = sum(
                1 for g in candidates
                if g.model == model and g.operation == operation and g.output_tokens is not None
            )
            rate = len(members) / group_total if group_total else None
            examples = tuple(Example(g.trace_id, g.span_id) for g in members[:3])
            findings.append(Finding(
                DETECTOR_ID, "Empty completion (0 output tokens)", Tier.HIGH, len(members),
                "operation in {chat, text_completion}, output_tokens==0, no tool_calls "
                "finish_reason, status not ERROR",
                examples, rate=rate, group=f"{model or 'unknown-model'}/{operation or 'unknown-op'}",
            ))

    structured_pool = [g for g in candidates if g.output_text]
    structured_hits = [g for g in structured_pool if is_structured_error_output(g.output_text)]
    if structured_hits:
        examples = tuple(Example(g.trace_id, g.span_id) for g in structured_hits[:3])
        findings.append(Finding(
            DETECTOR_ID, "Structured error envelope in completion output", Tier.HIGH, len(structured_hits),
            "output parses as a JSON error envelope (top-level 'error' key) or contains a "
            "runtime traceback signature",
            examples, rate=len(structured_hits) / len(structured_pool) if structured_pool else None,
        ))

    return DetectorResult(DETECTOR_ID, NAME, Status.RAN, denominator, None, tuple(findings))
