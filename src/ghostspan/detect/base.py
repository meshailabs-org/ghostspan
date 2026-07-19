"""Shared findings model + small stats helpers used by every detector."""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class Tier(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    INFO = "INFO"


class Status(str, Enum):
    RAN = "RAN"
    PARTIAL = "PARTIAL"
    SKIPPED = "SKIPPED"


@dataclass(frozen=True)
class Example:
    trace_id: str
    span_id: Optional[str] = None
    note: Optional[str] = None


@dataclass(frozen=True)
class Finding:
    detector_id: str
    title: str
    tier: Tier
    count: int
    rule: str
    examples: tuple[Example, ...] = ()
    rate: Optional[float] = None
    group: Optional[str] = None
    # False for always-on informational summaries (e.g. D6's top-costliest-
    # traces / spend-by-model): they are not a detected problem, so they
    # must never count toward a --fail-on breach even though they still
    # render normally in every report.
    gating: bool = True


@dataclass(frozen=True)
class DetectorResult:
    detector_id: str
    name: str
    status: Status
    denominator: int
    reason: Optional[str] = None
    findings: tuple[Finding, ...] = field(default_factory=tuple)


def median(values: list[float]) -> float:
    return statistics.median(values)


def mad(values: list[float], center: Optional[float] = None) -> float:
    """Median absolute deviation."""
    m = center if center is not None else median(values)
    return statistics.median([abs(v - m) for v in values])


def percentile(values: list[float], pct: float) -> float:
    """Nearest-rank percentile, 0 <= pct <= 100. Simple and dependency-free."""
    if not values:
        return 0.0
    ordered = sorted(values)
    k = max(0, min(len(ordered) - 1, int(round(pct / 100 * (len(ordered) - 1)))))
    return ordered[k]


def outlier_threshold(values: list[float], exclude_index: Optional[int] = None) -> float:
    """median + 6*MAD, or p99, whichever is higher (D6/D7 rule).

    Leave-one-out: `exclude_index`, when given, drops that value out of its
    own threshold computation. Nearest-rank p99 always lands on the group
    max for n<=51 (index round(0.99*(n-1)) == n-1 in that range), so without
    this the single most extreme point could never exceed its own p99 under
    a strict '>' comparison -- it would be comparing itself to itself.
    """
    pool = values if exclude_index is None else values[:exclude_index] + values[exclude_index + 1:]
    if not pool:
        return float("inf")
    m = median(pool)
    dev = mad(pool, m)
    return max(m + 6 * dev, percentile(pool, 99))


def group_by(items: list, key_fn) -> dict:
    out: dict = {}
    for item in items:
        out.setdefault(key_fn(item), []).append(item)
    return out


def group_outliers(items: list, group_fn, value_fn, min_samples: int) -> dict:
    """Group items, and for every group reaching min_samples flag members
    whose value exceeds the leave-one-out D6/D7 outlier threshold. Returns
    {group: (members, outliers)}; groups below min_samples are simply
    absent (caller reports them as ungated)."""
    out = {}
    for key, members in group_by(items, group_fn).items():
        if len(members) < min_samples:
            continue
        values = [value_fn(m) for m in members]
        outliers = [
            m for i, (m, v) in enumerate(zip(members, values))
            if v > outlier_threshold(values, exclude_index=i)
        ]
        out[key] = (members, outliers)
    return out
