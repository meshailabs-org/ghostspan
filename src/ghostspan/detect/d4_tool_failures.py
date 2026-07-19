"""D4: degraded tool-call success rate. MEDIUM tier.

Failure = ERROR status OR exception event OR error.type set OR a structured
error envelope in the output (D3 rules, deterministic only). Min 20 calls
per tool_name; flag rate > 20%. Ranked by absolute failure count."""

from __future__ import annotations

from typing import Optional

from ghostspan.detect.base import DetectorResult, Example, Finding, Status, Tier, group_by
from ghostspan.detect.views import is_structured_error_output, toolcall_from_span
from ghostspan.schema import StatusCode, TraceSet

DETECTOR_ID = "D4"
NAME = "Degraded tool-call success rate"

MIN_CALLS_PER_TOOL = 20
FAILURE_RATE_THRESHOLD = 0.20


def _is_failure(span, output_text) -> bool:
    if span.status_code == StatusCode.ERROR:
        return True
    if span.has_exception_event():
        return True
    if span.attrs.get("error.type"):
        return True
    return is_structured_error_output(output_text)


def run(traces: TraceSet, min_samples: Optional[int] = None) -> DetectorResult:
    min_calls = min_samples if min_samples is not None else MIN_CALLS_PER_TOOL
    calls = []
    for span in traces.all_spans():
        tc = toolcall_from_span(span)
        if tc is None or not tc.tool_name:
            continue
        calls.append((tc, span))

    if not calls:
        return DetectorResult(DETECTOR_ID, NAME, Status.SKIPPED, 0, "no tool-call spans found in this dataset")

    groups = group_by(calls, lambda pair: pair[0].tool_name)
    findings = []
    denominator = 0
    ranked = []
    for tool_name, members in groups.items():
        if len(members) < min_calls:
            continue
        denominator += len(members)
        failures = [(tc, s) for tc, s in members if _is_failure(s, tc.output)]
        rate = len(failures) / len(members)
        if rate > FAILURE_RATE_THRESHOLD:
            ranked.append((tool_name, failures, members, rate))

    ranked.sort(key=lambda r: len(r[1]), reverse=True)
    for tool_name, failures, members, rate in ranked:
        examples = tuple(Example(tc.trace_id, tc.span_id) for tc, s in failures[:3])
        findings.append(Finding(
            DETECTOR_ID, f"Tool '{tool_name}' failure rate above 20%", Tier.MEDIUM, len(failures),
            f"failure rate >20% among >=20 calls to the same tool_name ({len(failures)}/{len(members)} calls)",
            examples, rate=rate, group=tool_name,
        ))

    if denominator == 0:
        return DetectorResult(
            DETECTOR_ID, NAME, Status.SKIPPED, 0,
            "no tool reached the 20-call minimum sample size",
        )

    return DetectorResult(DETECTOR_ID, NAME, Status.RAN, denominator, None, tuple(findings))
