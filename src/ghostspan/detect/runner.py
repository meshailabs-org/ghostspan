"""Runs every detector over a TraceSet in spec order and returns the full
list of DetectorResult, in the fixed D1..D7 order the report renders."""

from __future__ import annotations

from typing import Optional

from ghostspan.detect import (
    d1_swallowed_errors,
    d2_truncation,
    d3_empty_completions,
    d4_tool_failures,
    d5_retry_loops,
    d6_cost_anomalies,
    d7_latency_anomalies,
)
from ghostspan.detect.base import DetectorResult
from ghostspan.schema import TraceSet


def run_all(
    traces: TraceSet,
    price_map: Optional[dict] = None,
    min_samples: Optional[int] = None,
) -> list[DetectorResult]:
    return [
        d1_swallowed_errors.run(traces),
        d2_truncation.run(traces, min_samples),
        d3_empty_completions.run(traces),
        d4_tool_failures.run(traces, min_samples),
        d5_retry_loops.run(traces),
        d6_cost_anomalies.run(traces, price_map, min_samples),
        d7_latency_anomalies.run(traces, min_samples),
    ]
