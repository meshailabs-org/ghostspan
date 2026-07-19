"""OTLP file-exporter JSON/JSONL parser. Accepts a single top-level
ExportTraceServiceRequest object, or JSONL (one such object per line).
Streams line-by-line whenever possible so large JSONL exports are never
held in memory as one document; a single pretty-printed JSON object is,
unavoidably with a stdlib-only parser, read as one document (a scoping
limitation -- the spec's actual multi-GB concern is the JSONL case)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator, Optional

from ghostspan.ingest.common import coerce_status_code, extract_content, to_ns
from ghostspan.schema import SkipRecord, Span, SpanEvent


def _flatten_value(value: dict):
    if not isinstance(value, dict):
        return None
    if "stringValue" in value:
        return value["stringValue"]
    if "intValue" in value:
        try:
            return int(value["intValue"])
        except (TypeError, ValueError):
            return None
    if "doubleValue" in value:
        return value["doubleValue"]
    if "boolValue" in value:
        return value["boolValue"]
    if "arrayValue" in value:
        values = (value.get("arrayValue") or {}).get("values", []) or []
        return [_flatten_value(v) for v in values]
    if "kvlistValue" in value:
        values = (value.get("kvlistValue") or {}).get("values", []) or []
        return flatten_attrs(values)
    return None


def flatten_attrs(kv_list: Optional[list]) -> dict:
    out: dict = {}
    for kv in kv_list or []:
        key = kv.get("key")
        if key is None:
            continue
        out[key] = _flatten_value(kv.get("value", {}))
    return out


def _build_span(raw: dict, resource_attrs: dict, trace_id_fallback: Optional[str]) -> Span:
    attrs = flatten_attrs(raw.get("attributes", []))
    events = tuple(
        SpanEvent(name=ev.get("name", ""), time_ns=to_ns(ev.get("timeUnixNano")),
                  attrs=flatten_attrs(ev.get("attributes", [])))
        for ev in raw.get("events", []) or []
    )
    status = raw.get("status", {}) or {}
    start_ns = to_ns(raw.get("startTimeUnixNano"))
    end_ns = to_ns(raw.get("endTimeUnixNano"))
    duration_ms = max(0.0, (end_ns - start_ns) / 1_000_000) if end_ns and start_ns else 0.0
    span_id = raw.get("spanId") or raw.get("span_id")
    trace_id = raw.get("traceId") or raw.get("trace_id") or trace_id_fallback
    if not span_id or not trace_id:
        raise ValueError("span missing spanId/traceId")
    _, _, content_present = extract_content(attrs, events)
    return Span(
        span_id=str(span_id), parent_id=(raw.get("parentSpanId") or raw.get("parent_span_id")) or None,
        trace_id=str(trace_id), name=raw.get("name", ""), kind=str(raw.get("kind", "")),
        start_ns=start_ns, end_ns=end_ns, duration_ms=duration_ms,
        status_code=coerce_status_code(status.get("code")), status_message=status.get("message"),
        attrs=attrs, events=events, resource_attrs=resource_attrs, content_present=content_present,
    )


def _iter_records(path: Path) -> Iterator[tuple[Optional[dict], Optional[str]]]:
    """Yield (request_dict, None) or (None, error_reason) per top-level record."""
    with open(path, "r", encoding="utf-8") as f:
        first_line = f.readline()
        stripped = first_line.strip()
        if not stripped:
            f.seek(0)
            try:
                yield json.load(f), None
            except json.JSONDecodeError as e:
                yield None, f"invalid JSON: {e}"
            return

        try:
            first_obj = json.loads(stripped)
        except json.JSONDecodeError:
            f.seek(0)
            try:
                yield json.load(f), None
            except json.JSONDecodeError as e:
                yield None, f"invalid JSON: {e}"
            return

        yield first_obj, None
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line), None
            except json.JSONDecodeError as e:
                yield None, f"malformed JSONL line: {e}"


def parse_otlp_file(path: Path) -> Iterator[tuple[Optional[Span], Optional[SkipRecord]]]:
    """Yield (span, None) for every well-formed span, or (None, SkipRecord)
    for every malformed record/span. Never raises on bad input data."""
    source = str(path)
    for request, err in _iter_records(path):
        if err is not None:
            yield None, SkipRecord(source_file=source, line=None, reason=err)
            continue
        for rs in (request or {}).get("resourceSpans", []) or []:
            resource_attrs = flatten_attrs((rs.get("resource") or {}).get("attributes", []))
            for ss in rs.get("scopeSpans", []) or []:
                for raw_span in ss.get("spans", []) or []:
                    try:
                        yield _build_span(raw_span, resource_attrs, None), None
                    except Exception as e:  # noqa: BLE001
                        yield None, SkipRecord(source_file=source, line=None, reason=str(e))


def sniff_is_otlp(path: Path) -> bool:
    try:
        with open(path, "r", encoding="utf-8") as f:
            line = f.readline().strip()
        if not line:
            return False
        obj = json.loads(line)
        return isinstance(obj, dict) and "resourceSpans" in obj
    except (json.JSONDecodeError, OSError):
        return False
