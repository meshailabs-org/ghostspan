"""D5: retry loops. MEDIUM tier. Sibling spans under one parent with an
identical signature, TIME-SEQUENTIAL (non-overlapping; overlap = parallel
fan-out, never fires). Fires at >=3 repeats, or >=2 with >=1 member
ERROR/exception/empty.

Content mode is decided PER SPAN, not dataset-wide: a span's signature only
includes its input hash when that span's own content was captured. Spans
without their own captured content fall back to a (name, model|tool,
max_tokens, temperature) signature and always go through the degraded-mode
failure gate (>=1 ERROR/exception/empty), regardless of whether some other
trace elsewhere in the dataset happened to capture content. Mixing the two
signature shapes in one group is impossible by construction (the tag is
part of the tuple), so content-having and content-less spans never collapse
into the same group just because they lack a distinguishing hash."""

from __future__ import annotations

from ghostspan.detect.base import DetectorResult, Example, Finding, Status, Tier
from ghostspan.detect.views import generation_from_span
from ghostspan.ingest.common import extract_content, sha256_hex
from ghostspan.schema import Generation, StatusCode, ToolCall, TraceSet

DETECTOR_ID = "D5"
NAME = "Retry loops"

MIN_REPEATS_UNCONDITIONAL = 3
MIN_REPEATS_WITH_FAILURE = 2


def _signature(span):
    if Generation.is_generation_span(span):
        model_or_tool = span.attrs.get("gen_ai.response.model") or span.attrs.get("gen_ai.request.model")
    elif ToolCall.is_tool_span(span):
        model_or_tool = span.attrs.get("gen_ai.tool.name") or span.name
    else:
        model_or_tool = None
    if span.content_present:
        input_text, _, _ = extract_content(span.attrs, span.events)
        return ("content", span.name, model_or_tool, sha256_hex(input_text))
    return ("degraded", span.name, model_or_tool, span.attrs.get("gen_ai.request.max_tokens"),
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
    instances = []
    denominator = 0
    saw_content_group = False
    saw_degraded_group = False

    for trace in traces.traces:
        for parent_id, siblings in trace.children.items():
            if len(siblings) < 2:
                continue
            by_sig: dict = {}
            for s in siblings:
                by_sig.setdefault(_signature(s), []).append(s)
            for sig, members in by_sig.items():
                if len(members) < 2:
                    continue
                is_content_group = sig[0] == "content"
                saw_content_group = saw_content_group or is_content_group
                saw_degraded_group = saw_degraded_group or not is_content_group
                denominator += len(members)
                for run_spans in _non_overlapping_runs(members):
                    if len(run_spans) < 2:
                        continue
                    has_failure = any(_is_failed_or_empty(s) for s in run_spans)
                    if is_content_group:
                        fires = len(run_spans) >= MIN_REPEATS_UNCONDITIONAL or (
                            len(run_spans) >= MIN_REPEATS_WITH_FAILURE and has_failure
                        )
                    else:
                        # Degraded mode for this span's own signature: content
                        # wasn't captured, so a repeat can only be trusted as
                        # a retry when there is an explicit failure signal.
                        fires = has_failure
                    if not fires:
                        continue
                    instances.append((trace.trace_id, run_spans, is_content_group))

    if denominator == 0:
        return DetectorResult(
            DETECTOR_ID, NAME, Status.SKIPPED, 0,
            "no parent span has >=2 children to evaluate for retry patterns",
        )

    findings = []
    if instances:
        examples = tuple(
            Example(tid, run_spans[0].span_id,
                    f"{len(run_spans)} sequential repeats" + ("" if is_c else " (degraded mode)"))
            for tid, run_spans, is_c in instances[:3]
        )
        rule = (
            "sibling spans, identical signature, time-sequential (non-overlapping); "
            ">=3 repeats, or >=2 with >=1 ERROR/exception/empty, when the span's own content "
            "was captured; when it was not, signature drops to (name, model|tool, max_tokens, "
            "temperature) and a fire additionally requires >=1 ERROR/exception/empty (per-span "
            "degraded mode, decided independently of any other trace in the dataset)"
        )
        findings.append(Finding(DETECTOR_ID, "Possible retry loop", Tier.MEDIUM, len(instances), rule, examples))

    if saw_degraded_group and not saw_content_group:
        status = Status.PARTIAL
        reason = (
            "every evaluated group ran in degraded mode: no span in any repeated-call "
            "group had its own content captured"
        )
    else:
        status, reason = Status.RAN, None
    return DetectorResult(DETECTOR_ID, NAME, status, denominator, reason, tuple(findings))
