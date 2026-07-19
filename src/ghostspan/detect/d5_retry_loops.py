"""D5: retry loops. MEDIUM tier. Sibling spans under one parent with an
identical signature, TIME-SEQUENTIAL (non-overlapping; overlap = parallel
fan-out, never fires). Fires at >=3 repeats, or >=2 with >=1 member
ERROR/exception/empty. Degraded mode (no captured content anywhere):
signature drops the input hash, falls back to (name, model|tool,
max_tokens, temperature), and a fire additionally requires >=1 ERROR/empty
member since repeats can't otherwise be confirmed identical."""

from __future__ import annotations

from ghostspan.detect.base import DetectorResult, Example, Finding, Status, Tier
from ghostspan.detect.views import generation_from_span
from ghostspan.ingest.common import extract_content, sha256_hex
from ghostspan.schema import Generation, StatusCode, ToolCall, TraceSet

DETECTOR_ID = "D5"
NAME = "Retry loops"

MIN_REPEATS_UNCONDITIONAL = 3
MIN_REPEATS_WITH_FAILURE = 2


def _signature(span, content_mode: bool):
    if Generation.is_generation_span(span):
        model_or_tool = span.attrs.get("gen_ai.response.model") or span.attrs.get("gen_ai.request.model")
    elif ToolCall.is_tool_span(span):
        model_or_tool = span.attrs.get("gen_ai.tool.name") or span.name
    else:
        model_or_tool = None
    if content_mode:
        input_text, _, present = extract_content(span.attrs, span.events)
        h = sha256_hex(input_text) if present else None
        return (span.name, model_or_tool, h)
    return (span.name, model_or_tool, span.attrs.get("gen_ai.request.max_tokens"),
            span.attrs.get("gen_ai.request.temperature"))


def _is_failed_or_empty(span) -> bool:
    if span.status_code == StatusCode.ERROR or span.has_exception_event():
        return True
    gen = generation_from_span(span)
    return gen is not None and gen.output_tokens == 0


def _non_overlapping_runs(spans: list) -> list[list]:
    ordered = sorted(spans, key=lambda s: s.start_ns)
    runs: list[list] = []
    current = [ordered[0]]
    for nxt in ordered[1:]:
        if nxt.start_ns >= current[-1].end_ns:
            current.append(nxt)
        else:
            runs.append(current)
            current = [nxt]
    runs.append(current)
    return runs


def run(traces: TraceSet) -> DetectorResult:
    content_mode = traces.coverage.generations_with_content > 0
    instances = []
    denominator = 0

    for trace in traces.traces:
        for parent_id, siblings in trace.children.items():
            if len(siblings) < 2:
                continue
            by_sig: dict = {}
            for s in siblings:
                by_sig.setdefault(_signature(s, content_mode), []).append(s)
            for sig, members in by_sig.items():
                if len(members) < 2:
                    continue
                denominator += len(members)
                for run_spans in _non_overlapping_runs(members):
                    if len(run_spans) < 2:
                        continue
                    has_failure = any(_is_failed_or_empty(s) for s in run_spans)
                    fires = len(run_spans) >= MIN_REPEATS_UNCONDITIONAL or (
                        len(run_spans) >= MIN_REPEATS_WITH_FAILURE and has_failure
                    )
                    if content_mode and not fires:
                        continue
                    if not content_mode and not (len(run_spans) >= 2 and has_failure):
                        continue
                    instances.append((trace.trace_id, run_spans))

    if denominator == 0:
        return DetectorResult(
            DETECTOR_ID, NAME, Status.SKIPPED, 0,
            "no parent span has >=2 children to evaluate for retry patterns",
        )

    findings = []
    if instances:
        examples = tuple(
            Example(tid, run_spans[0].span_id, f"{len(run_spans)} sequential repeats")
            for tid, run_spans in instances[:3]
        )
        rule = (
            "sibling spans, identical signature, time-sequential (non-overlapping); "
            ">=3 repeats, or >=2 with >=1 ERROR/exception/empty"
        )
        if not content_mode:
            rule += " -- retry detection ran in degraded mode (no captured content in dataset)"
        findings.append(Finding(DETECTOR_ID, "Possible retry loop", Tier.MEDIUM, len(instances), rule, examples))

    status = Status.PARTIAL if not content_mode else Status.RAN
    reason = "retry detection ran in degraded mode: no captured content in dataset" if not content_mode else None
    return DetectorResult(DETECTOR_ID, NAME, status, denominator, reason, tuple(findings))
