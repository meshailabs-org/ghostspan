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


def outlier_threshold(values: list[float]) -> float:
    """median + 6*MAD, or p99, whichever is higher (D6/D7 rule)."""
    m = median(values)
    dev = mad(values, m)
    return max(m + 6 * dev, percentile(values, 99))


def group_by(items: list, key_fn) -> dict:
    out: dict = {}
    for item in items:
        out.setdefault(key_fn(item), []).append(item)
    return out


def group_outliers(items: list, group_fn, value_fn, min_samples: int) -> dict:
    """Group items, and for every group reaching min_samples compute the
    D6/D7 outlier threshold. Returns {group: (members, outliers)}; groups
    below min_samples are simply absent (caller reports them as ungated)."""
    out = {}
    for key, members in group_by(items, group_fn).items():
        if len(members) < min_samples:
            continue
        values = [value_fn(m) for m in members]
        threshold = outlier_threshold(values)
        out[key] = (members, [m for m, v in zip(members, values) if v > threshold])
    return out
