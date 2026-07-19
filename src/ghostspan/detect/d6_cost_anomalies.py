"""D6: cost anomalies. Detection runs on TOKENS (ground truth); dollar
figures are display-only estimates from the bundled pricing table (or a
user-supplied --price-map), never the detection signal. Framed as
"unusually expensive vs peers", never "waste"/"failure". Per (model,
operation) group with >=30 samples: flag spans above median + 6*MAD or
p99, whichever higher; below that, "insufficient volume for a baseline"
rather than a silent skip. Top-N costliest traces and spend-by-model are
always-on informational output, not gated by sample size."""

from __future__ import annotations

from typing import Optional

from ghostspan.detect.base import DetectorResult, Example, Finding, Status, Tier, group_outliers
from ghostspan.detect.views import generation_from_span
from ghostspan.pricing import PRICES_AS_OF
from ghostspan.schema import TraceSet

DETECTOR_ID = "D6"
NAME = "Cost anomalies"

MIN_GROUP_SAMPLES = 30
TOP_N_TRACES = 5


def run(
    traces: TraceSet,
    price_map: Optional[dict] = None,
    min_samples: Optional[int] = None,
) -> DetectorResult:
    min_group_samples = min_samples if min_samples is not None else MIN_GROUP_SAMPLES
    generations = []
    for trace in traces.traces:
        for span in trace.spans:
            gen = generation_from_span(span, price_map)
            if gen is not None and gen.input_tokens is not None and gen.output_tokens is not None:
                generations.append(gen)

    if not generations:
        return DetectorResult(
            DETECTOR_ID, NAME, Status.SKIPPED, 0,
            "no generation spans report both input and output token counts",
        )

    findings = []
    value_fn = lambda g: float((g.input_tokens or 0) + (g.output_tokens or 0))  # noqa: E731
    groups = group_outliers(generations, lambda g: (g.model, g.operation), value_fn, min_group_samples)
    any_group_ran = bool(groups)
    for (model, operation), (members, outliers) in groups.items():
        if not outliers:
            continue
        examples = tuple(Example(g.trace_id, g.span_id) for g in outliers[:3])
        group_label = f"{model or 'unknown-model'}/{operation or 'unknown-op'}"
        findings.append(Finding(
            DETECTOR_ID, "Unusually expensive generation vs peers", Tier.MEDIUM, len(outliers),
            f"total tokens above median + 6*MAD or p99 (whichever higher) within {group_label} "
            f"(n={len(members)})",
            examples, group=group_label,
        ))

    with_cost = [g for g in generations if g.cost_estimate is not None]
    cost_coverage = len(with_cost) / len(generations) if generations else 0.0
    if with_cost:
        by_trace: dict[str, float] = {}
        for g in with_cost:
            by_trace[g.trace_id] = by_trace.get(g.trace_id, 0.0) + g.cost_estimate
        top_traces = sorted(by_trace.items(), key=lambda kv: kv[1], reverse=True)[:TOP_N_TRACES]
        examples = tuple(Example(tid, None, f"${cost:.4f}") for tid, cost in top_traces)
        findings.append(Finding(
            DETECTOR_ID, f"Top {len(top_traces)} costliest traces (estimated at {PRICES_AS_OF} prices)",
            Tier.INFO, len(top_traces),
            f"informational only; cost-coverage {cost_coverage:.0%} of generations have a known "
            "price (unknown models are tokens-only)",
            examples, gating=False,
        ))
        by_model: dict[str, float] = {}
        for g in with_cost:
            by_model[g.model or "unknown-model"] = by_model.get(g.model or "unknown-model", 0.0) + g.cost_estimate
        model_summary = ", ".join(
            f"{m}: ${c:.4f}" for m, c in sorted(by_model.items(), key=lambda kv: kv[1], reverse=True)
        )
        findings.append(Finding(
            DETECTOR_ID, "Spend by model (informational)", Tier.INFO, len(by_model),
            f"estimated at {PRICES_AS_OF} prices; cost-coverage {cost_coverage:.0%}: {model_summary}", (),
            gating=False,
        ))
    else:
        findings.append(Finding(
            DETECTOR_ID, "No cost estimate available", Tier.INFO, 0,
            "no generation model in this dataset matched the bundled pricing table or a "
            "supplied --price-map; token totals are still available above",
            (), gating=False,
        ))

    status = Status.RAN if any_group_ran else Status.PARTIAL
    reason = (
        None if any_group_ran
        else f"insufficient volume for a baseline (min {min_group_samples} samples per model/operation group)"
    )
    return DetectorResult(DETECTOR_ID, NAME, status, len(generations), reason, tuple(findings))
