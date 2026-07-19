"""Shared formatting helpers for the terminal and markdown renderers."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from ghostspan.detect.base import Example
from ghostspan.ingest.common import extract_content
from ghostspan.redact import redact_snippet


def format_ns(ns: Optional[int]) -> str:
    if not ns:
        return "unknown"
    return datetime.fromtimestamp(ns / 1_000_000_000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def format_time_range(time_range: tuple[Optional[int], Optional[int]]) -> str:
    start, end = time_range
    if start is None and end is None:
        return "unknown"
    return f"{format_ns(start)} to {format_ns(end)}"


def format_example(ex: Example) -> str:
    parts = [f"trace={ex.trace_id}"]
    if ex.span_id:
        parts.append(f"span={ex.span_id}")
    if ex.note:
        parts.append(f"({ex.note})")
    return " ".join(parts)


def header_fields(report) -> list[tuple[str, str]]:
    ts = report.trace_set
    files = ", ".join(ts.source_files) if ts.source_files else "none"
    models = ", ".join(ts.models) if ts.models else "none detected"
    systems = ", ".join(ts.systems) if ts.systems else "none detected"
    return [
        ("Files scanned", files),
        ("Format", ts.format_detected),
        ("Traces", str(ts.trace_count)),
        ("Spans", str(ts.span_count)),
        ("Generations", str(ts.generation_count)),
        ("Time range", format_time_range(ts.time_range)),
        ("Models", models),
        ("Systems", systems),
        ("Skipped/malformed input records", f"{len(ts.skipped)} (not silently dropped, see coverage below)"),
        ("ghostspan version", report.version),
    ]


def coverage_rows(report) -> list[tuple[str, str, str, str]]:
    rows = []
    for dr in report.detector_results:
        rows.append((dr.detector_id, dr.status.value, str(dr.denominator), dr.reason or ""))
    return rows


def find_span(trace_set, trace_id: str, span_id: Optional[str]):
    for t in trace_set.traces:
        if t.trace_id == trace_id and span_id:
            return t.by_id.get(span_id)
    return None


def content_snippet(trace_set, ex: Example, patterns: list, max_chars: int) -> str:
    """Redacted content for one example, or "" if unavailable. Caller opts
    in explicitly (--show-content / --content-in-file) before calling this."""
    span = find_span(trace_set, ex.trace_id, ex.span_id)
    if span is None:
        return ""
    in_text, out_text, _ = extract_content(span.attrs, span.events)
    raw = out_text or in_text
    return redact_snippet(raw, patterns, max_chars) if raw else ""
