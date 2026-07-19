"""Path walking, format sniffing, and TraceSet assembly: turns the flat
stream of (Span, SkipRecord) pairs from the individual parsers into the
grouped, indexed TraceSet everything downstream operates on."""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Iterable, Optional

from ghostspan.ingest.langfuse import iso_to_ns, parse_langfuse_file, sniff_is_langfuse
from ghostspan.ingest.otlp import parse_otlp_file, sniff_is_otlp
from ghostspan.schema import Coverage, Generation, SkipRecord, Span, Trace, TraceSet, ToolCall

_RELATIVE_RE = re.compile(r"^(\d+)(s|m|h|d|w)$")
_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}


class InputError(Exception):
    """Raised when zero spans could be parsed from any input (exit code 3)."""


def parse_time_arg(value: str, now_ns: Optional[int] = None) -> int:
    now_ns = now_ns if now_ns is not None else int(time.time() * 1_000_000_000)
    m = _RELATIVE_RE.match(value.strip())
    if m:
        amount, unit = int(m.group(1)), m.group(2)
        return now_ns - amount * _UNIT_SECONDS[unit] * 1_000_000_000
    if len(value.strip()) == 10 and value.count("-") == 2:  # YYYY-MM-DD
        value = value.strip() + "T00:00:00Z"
    ns = iso_to_ns(value.strip())
    if ns is None:
        raise ValueError(f"could not parse time value: {value!r} (expected '7d' or ISO 8601)")
    return ns


def discover_files(paths: Iterable[str]) -> list[Path]:
    out: list[Path] = []
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            out.extend(sorted(p.rglob("*.json")))
            out.extend(sorted(p.rglob("*.jsonl")))
        elif p.is_file():
            out.append(p)
    return out


def detect_format(path: Path, forced: Optional[str]) -> str:
    if forced and forced != "auto":
        return forced
    if sniff_is_otlp(path):
        return "otlp"
    if sniff_is_langfuse(path):
        return "langfuse"
    return "unknown"


def build_trace_set(
    paths: Iterable[str],
    fmt: str = "auto",
    since: Optional[str] = None,
    until: Optional[str] = None,
) -> TraceSet:
    files = discover_files(paths)
    since_ns = parse_time_arg(since) if since else None
    until_ns = parse_time_arg(until) if until else None

    spans_by_trace: dict[str, list[Span]] = {}
    skipped: list[SkipRecord] = []
    source_files: list[str] = []
    formats_seen: set[str] = set()

    generations_total = 0
    generations_with_content = 0
    has_execute_tool = False
    models: set[str] = set()
    systems: set[str] = set()

    for path in files:
        fmt_here = detect_format(path, fmt)
        if fmt_here == "unknown":
            skipped.append(SkipRecord(source_file=str(path), line=None, reason="unrecognized format"))
            continue
        formats_seen.add(fmt_here)
        source_files.append(str(path))
        parser = parse_otlp_file if fmt_here == "otlp" else parse_langfuse_file

        for span, skip in parser(path):
            if skip is not None:
                skipped.append(skip)
                continue
            assert span is not None
            if since_ns is not None and span.start_ns and span.start_ns < since_ns:
                continue
            if until_ns is not None and span.start_ns and span.start_ns > until_ns:
                continue

            spans_by_trace.setdefault(span.trace_id, []).append(span)

            if ToolCall.is_tool_span(span) and span.attrs.get("gen_ai.operation.name") == "execute_tool":
                has_execute_tool = True

            if Generation.is_generation_span(span):
                generations_total += 1
                if span.content_present:
                    generations_with_content += 1
                model = span.attrs.get("gen_ai.response.model") or span.attrs.get("gen_ai.request.model")
                if model:
                    models.add(str(model))
                system = span.attrs.get("gen_ai.system")
                if system:
                    systems.add(str(system))

    if not spans_by_trace:
        raise InputError("no parseable spans found in any input path")

    traces: list[Trace] = []
    for trace_id, spans in spans_by_trace.items():
        by_id = {s.span_id for s in spans}
        roots = tuple(s.span_id for s in spans if not s.parent_id or s.parent_id not in by_id)
        starts = [s.start_ns for s in spans if s.start_ns]
        ends = [s.end_ns for s in spans if s.end_ns]
        traces.append(Trace(
            trace_id=trace_id, spans=tuple(spans), root_span_ids=roots,
            start_ns=min(starts) if starts else 0, end_ns=max(ends) if ends else 0,
        ))
    traces.sort(key=lambda t: t.start_ns)

    span_count = sum(len(t.spans) for t in traces)
    all_starts = [t.start_ns for t in traces if t.start_ns]
    all_ends = [t.end_ns for t in traces if t.end_ns]
    time_range = (min(all_starts) if all_starts else None, max(all_ends) if all_ends else None)

    coverage = Coverage(
        generations_with_content=generations_with_content, has_execute_tool_spans=has_execute_tool,
    )

    return TraceSet(
        traces=tuple(traces), source_files=tuple(source_files),
        format_detected="+".join(sorted(formats_seen)) if formats_seen else "unknown",
        span_count=span_count, trace_count=len(traces), generation_count=generations_total,
        time_range=time_range, models=tuple(sorted(models)), systems=tuple(sorted(systems)),
        coverage=coverage, skipped=tuple(skipped),
    )
