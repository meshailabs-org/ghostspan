"""D1: errors not surfaced to trace root, plus an abandoned-tool-call
sub-signal. HIGH tier (MEDIUM sub-tier), deterministic, no thresholds."""

from __future__ import annotations

from ghostspan.detect.base import DetectorResult, Example, Finding, Status, Tier
from ghostspan.detect.views import generation_from_span, is_abandoned_tool_call_signal
from ghostspan.schema import StatusCode, TraceSet

DETECTOR_ID = "D1"
NAME = "Swallowed errors"


def run(traces: TraceSet) -> DetectorResult:
    high_examples, medium_examples = [], []
    high_count = medium_count = denominator = 0
    cyclic_trace_ids: set[str] = set()

    for trace in traces.traces:
        for span in trace.spans:
            if span.status_code != StatusCode.ERROR:
                continue
            ancestors = trace.ancestors(span)
            if ancestors is None:
                # Cyclic parent_id chain: there is no genuine root to
                # compare against, so this span (and its trace) is dropped
                # from the denominator rather than mislabeling an arbitrary
                # cycle-break point as HIGH or MEDIUM.
                cyclic_trace_ids.add(trace.trace_id)
                continue
            if not ancestors:
                continue  # span IS the root: nothing to swallow into
            denominator += 1
            if any(a.status_code == StatusCode.ERROR for a in ancestors):
                continue  # error did surface up the chain
            root = ancestors[-1]
            if root.status_code == StatusCode.OK:
                high_count += 1
                if len(high_examples) < 3:
                    high_examples.append(Example(trace.trace_id, span.span_id, "root status OK"))
            else:
                medium_count += 1
                if len(medium_examples) < 3:
                    medium_examples.append(Example(trace.trace_id, span.span_id, "root status UNSET"))

    findings = []
    if high_count:
        findings.append(Finding(
            DETECTOR_ID, "Error not surfaced to trace root (root status OK)", Tier.HIGH, high_count,
            "descendant span status==ERROR while root and intervening ancestors are UNSET/OK; "
            "root explicitly OK",
            tuple(high_examples),
        ))
    if medium_count:
        findings.append(Finding(
            DETECTOR_ID, "Error not surfaced to trace root (root status UNSET)", Tier.MEDIUM, medium_count,
            "descendant span status==ERROR while root and intervening ancestors are UNSET/OK; root UNSET",
            tuple(medium_examples),
        ))

    reason_parts = []
    if cyclic_trace_ids:
        reason_parts.append(
            f"{len(cyclic_trace_ids)} trace(s) excluded: cyclic parent_id chain, no well-defined root"
        )
    if not traces.coverage.has_execute_tool_spans:
        reason_parts.append(
            "abandoned tool-call sub-signal skipped: no execute_tool spans found anywhere in this dataset"
        )
    else:
        abandoned = _abandoned_tool_calls(traces)
        if abandoned is not None:
            findings.append(abandoned)

    reason = "; ".join(reason_parts) or None
    status = Status.PARTIAL if reason else Status.RAN
    return DetectorResult(DETECTOR_ID, NAME, status, denominator, reason, tuple(findings))


def _abandoned_tool_calls(traces: TraceSet):
    examples = []
    count = 0
    for trace in traces.traces:
        tool_spans = [s for s in trace.spans if s.attrs.get("gen_ai.operation.name") == "execute_tool"]
        for span in trace.spans:
            gen = generation_from_span(span)
            if gen is None or not is_abandoned_tool_call_signal(gen.finish_reasons):
                continue
            subsequent = [t for t in tool_spans if t.start_ns > span.end_ns]
            if not subsequent:
                count += 1
                if len(examples) < 3:
                    examples.append(Example(trace.trace_id, span.span_id))
    if count == 0:
        return None
    return Finding(
        DETECTOR_ID, "Abandoned tool call (no execute_tool span found afterward)", Tier.HIGH, count,
        "finish_reasons contains tool_calls/function_call and no subsequent execute_tool span "
        "exists in the trace",
        tuple(examples),
    )
