"""D7: latency anomalies. INFO tier always. Per (model, operation) group
with >=30 samples: flag spans above median + 6*MAD or p99, whichever
higher. Timeouts (exception type containing timeout/deadline) are flagged
separately, deterministically, with no sample-size gate. Span duration is
wall-clock span time, not time-to-first-token; no UX-latency claim made."""

from __future__ import annotations

from typing import Optional

from ghostspan.detect.base import DetectorResult, Example, Finding, Status, Tier, group_outliers
from ghostspan.detect.views import generation_from_span
from ghostspan.schema import TraceSet

DETECTOR_ID = "D7"
NAME = "Latency anomalies"

MIN_GROUP_SAMPLES = 30
METHOD_NOTE = "span duration is not time-to-first-token; no UX-latency claim is made"


def run(traces: TraceSet, min_samples: Optional[int] = None) -> DetectorResult:
    min_group_samples = min_samples if min_samples is not None else MIN_GROUP_SAMPLES
    generations = []
    for span in traces.all_spans():
        gen = generation_from_span(span)
        if gen is not None:
            generations.append((gen, span))

    # Timeouts are deterministic and ungated: they run over every span, not
    # just generations, so a dataset with zero generation spans still gets
    # timeout coverage.
    findings = []
    timeouts = []
    for span in traces.all_spans():
        exc = (span.exception_type() or "").lower()
        if "timeout" in exc or "deadline" in exc:
            timeouts.append(span)
    if timeouts:
        examples = tuple(Example(s.trace_id, s.span_id) for s in timeouts[:3])
        findings.append(Finding(
            DETECTOR_ID, "Timeouts", Tier.INFO, len(timeouts),
            "exception event with exception.type containing 'timeout' or 'deadline'", examples,
        ))

    if not generations:
        if timeouts:
            reason = "no generation spans for duration-outlier analysis; timeouts still scanned above"
            return DetectorResult(DETECTOR_ID, NAME, Status.PARTIAL, 0, reason, tuple(findings))
        return DetectorResult(DETECTOR_ID, NAME, Status.SKIPPED, 0, "no generation spans in this dataset")

    groups = group_outliers(
        generations, lambda pair: (pair[0].model, pair[0].operation), lambda pair: pair[1].duration_ms,
        min_group_samples,
    )
    any_group_ran = bool(groups)
    for (model, operation), (members, outliers) in groups.items():
        if not outliers:
            continue
        examples = tuple(Example(g.trace_id, g.span_id) for g, s in outliers[:3])
        group_label = f"{model or 'unknown-model'}/{operation or 'unknown-op'}"
        findings.append(Finding(
            DETECTOR_ID, "Unusually slow generation vs peers", Tier.INFO, len(outliers),
            f"duration above median + 6*MAD or p99 (whichever higher) within {group_label} "
            f"(n={len(members)}); {METHOD_NOTE}",
            examples, group=group_label,
        ))

    status = Status.RAN if any_group_ran else Status.PARTIAL
    reason = (
        None if any_group_ran
        else f"insufficient volume for a baseline (min {min_group_samples} samples per model/operation group)"
    )
    return DetectorResult(DETECTOR_ID, NAME, status, len(generations), reason, tuple(findings))
