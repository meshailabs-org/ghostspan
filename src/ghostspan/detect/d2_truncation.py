"""D2: finish_reason anomalies. HIGH for content_filter (always reported),
MEDIUM for a length-rate above 5% in groups of >=20 samples. FP guard:
downgrade to informational when max_tokens is uniformly small across the
group (truncation is then likely intentional, not a silent failure)."""

from __future__ import annotations

from typing import Optional

from ghostspan.detect.base import DetectorResult, Example, Finding, Status, Tier, group_by
from ghostspan.detect.views import generation_from_span
from ghostspan.schema import TraceSet

DETECTOR_ID = "D2"
NAME = "Truncation / finish_reason anomalies"

MIN_GROUP_SAMPLES = 20
LENGTH_RATE_THRESHOLD = 0.05
SMALL_MAX_TOKENS = 512  # assumption: spec leaves "uniformly small" undefined


def run(traces: TraceSet, min_samples: Optional[int] = None) -> DetectorResult:
    min_group_samples = min_samples if min_samples is not None else MIN_GROUP_SAMPLES
    generations = []
    for span in traces.all_spans():
        gen = generation_from_span(span)
        if gen is not None and gen.finish_reasons is not None:
            generations.append(gen)

    if not generations:
        return DetectorResult(
            DETECTOR_ID, NAME, Status.SKIPPED, 0,
            "no generation spans carry finish_reasons in this dataset",
        )

    findings = []

    # HIGH: any content_filter occurrence, reported directly, no threshold.
    cf = [g for g in generations if "content_filter" in (g.finish_reasons or ())]
    if cf:
        examples = tuple(Example(g.trace_id, g.span_id) for g in cf[:3])
        findings.append(Finding(
            DETECTOR_ID, "Completions stopped by content_filter", Tier.HIGH, len(cf),
            "finish_reasons contains content_filter", examples, rate=len(cf) / len(generations),
        ))

    # MEDIUM (or downgraded to INFO): length-rate > 5% per (model, operation) group.
    groups = group_by(generations, lambda g: (g.model, g.operation))
    for (model, operation), members in groups.items():
        if len(members) < min_group_samples:
            continue
        length_hits = [g for g in members if "length" in (g.finish_reasons or ())]
        rate = len(length_hits) / len(members)
        if rate <= LENGTH_RATE_THRESHOLD or not length_hits:
            continue
        max_tokens_vals = {g.max_tokens for g in length_hits if g.max_tokens is not None}
        label = f"{model or 'unknown-model'}/{operation or 'unknown-op'}"
        examples = tuple(Example(g.trace_id, g.span_id) for g in length_hits[:3])
        if len(max_tokens_vals) == 1 and next(iter(max_tokens_vals)) <= SMALL_MAX_TOKENS:
            mt = next(iter(max_tokens_vals))
            findings.append(Finding(
                DETECTOR_ID, f"Truncation likely intentional (max_tokens ~= {mt})", Tier.INFO,
                len(length_hits),
                f"length finish_reason rate {rate:.1%} in group >=20, but max_tokens is "
                f"uniformly small (~{mt}); downgraded from MEDIUM",
                examples, rate=rate, group=label,
            ))
        else:
            findings.append(Finding(
                DETECTOR_ID, "Elevated length-truncation rate", Tier.MEDIUM, len(length_hits),
                "length finish_reason rate >5% in a group of >=20 samples",
                examples, rate=rate, group=label,
            ))

    return DetectorResult(DETECTOR_ID, NAME, Status.RAN, len(generations), None, tuple(findings))
