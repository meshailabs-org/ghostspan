"""Test-only helpers for building OTLP / Langfuse wire-format fixtures
without hand-typing verbose JSON in every test. Not collected by pytest."""

from __future__ import annotations

import json
from pathlib import Path

_STATUS_CODE = {"UNSET": 0, "OK": 1, "ERROR": 2}


def _value(v):
    if isinstance(v, bool):
        return {"boolValue": v}
    if isinstance(v, int):
        return {"intValue": str(v)}
    if isinstance(v, float):
        return {"doubleValue": v}
    if isinstance(v, (list, tuple)):
        return {"arrayValue": {"values": [_value(x) for x in v]}}
    return {"stringValue": str(v)}


def kv(key, value):
    return {"key": key, "value": _value(value)}


def make_span(
    span_id, trace_id, name="chat", parent_id=None, status="UNSET", status_message=None,
    start_ns=1_000_000_000, duration_ns=100_000_000, attrs=None, events=None,
):
    span = {
        "traceId": trace_id, "spanId": span_id, "name": name, "kind": 1,
        "startTimeUnixNano": str(start_ns), "endTimeUnixNano": str(start_ns + duration_ns),
        "attributes": [kv(k, v) for k, v in (attrs or {}).items()],
        "status": {"code": _STATUS_CODE[status]},
        "events": [
            {"name": e["name"], "timeUnixNano": str(e.get("time_ns", start_ns)),
             "attributes": [kv(k, v) for k, v in e.get("attrs", {}).items()]}
            for e in (events or [])
        ],
    }
    if parent_id:
        span["parentSpanId"] = parent_id
    if status_message:
        span["status"]["message"] = status_message
    return span


def wrap_request(spans, resource_attrs=None):
    return {"resourceSpans": [{
        "resource": {"attributes": [kv(k, v) for k, v in (resource_attrs or {}).items()]},
        "scopeSpans": [{"spans": spans}],
    }]}


def write_otlp_jsonl(path: Path, requests: list[dict]) -> Path:
    with open(path, "w", encoding="utf-8") as f:
        for req in requests:
            f.write(json.dumps(req) + "\n")
    return path


def write_otlp_spans(path: Path, spans: list[dict], resource_attrs=None) -> Path:
    """Convenience: one request, one resource, all spans in one scope."""
    return write_otlp_jsonl(path, [wrap_request(spans, resource_attrs)])


def make_observation(
    obs_id, trace_id, obs_type="GENERATION", parent_id=None, name=None,
    start="2026-01-01T00:00:00Z", end="2026-01-01T00:00:01Z", level="DEFAULT",
    status_message=None, model=None, usage=None, input=None, output=None, cost=None,
):
    obs = {
        "id": obs_id, "traceId": trace_id, "type": obs_type, "name": name or obs_type.lower(),
        "startTime": start, "endTime": end, "level": level,
    }
    if parent_id:
        obs["parentObservationId"] = parent_id
    if status_message:
        obs["statusMessage"] = status_message
    if model:
        obs["model"] = model
    if usage:
        obs["usage"] = usage
    if input is not None:
        obs["input"] = input
    if output is not None:
        obs["output"] = output
    if cost is not None:
        obs["calculatedTotalCost"] = cost
    return obs


def write_langfuse(path: Path, observations: list[dict], traces: list[dict] | None = None) -> Path:
    doc = {"observations": observations}
    if traces:
        doc["traces"] = traces
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path
