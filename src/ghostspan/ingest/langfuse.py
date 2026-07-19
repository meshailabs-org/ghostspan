"""Langfuse JSON export parser. Accepts a top-level array of "observation"
objects, or an object with "observations" (list) and optional "traces"
(list, used only to synthesize a root span for traces whose root
observation was not exported). Wire shape is not strictly standardized;
this is the simplest reasonable mapping. Observation -> Span; type ==
GENERATION -> gen_ai.* attrs synthesized so it also reads as a Generation;
level == ERROR -> ERROR status, else UNSET. finish_reasons are usually
absent here; dependent detectors report SKIPPED rather than guessing."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from ghostspan.ingest.common import extract_content
from ghostspan.schema import SkipRecord, Span, StatusCode

_ISO_RE = re.compile(
    r"^(?P<y>\d{4})-(?P<mo>\d{2})-(?P<d>\d{2})[T ]"
    r"(?P<h>\d{2}):(?P<mi>\d{2}):(?P<s>\d{2})"
    r"(?:\.(?P<frac>\d+))?"
    r"(?P<tz>Z|[+-]\d{2}:?\d{2})?$"
)


def iso_to_ns(value: Optional[str]) -> Optional[int]:
    if not value or not isinstance(value, str):
        return None
    m = _ISO_RE.match(value.strip())
    if not m:
        return None
    frac = m.group("frac") or "0"
    frac_ns = int((frac + "000000000")[:9])
    dt = datetime(int(m["y"]), int(m["mo"]), int(m["d"]), int(m["h"]), int(m["mi"]), int(m["s"]),
                  tzinfo=timezone.utc)
    tz = m.group("tz")
    if tz and tz != "Z":
        sign = 1 if tz[0] == "+" else -1
        digits = tz[1:].replace(":", "")
        dt = dt - sign * timedelta(hours=int(digits[:2]), minutes=int(digits[2:4]))
    td = dt - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (td.days * 86400 + td.seconds) * 1_000_000_000 + frac_ns


def _stringify(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return json.dumps(value, default=str)


def _usage_tokens(usage: Any) -> tuple[Optional[int], Optional[int]]:
    if not isinstance(usage, dict):
        return None, None
    inp = usage.get("input") if usage.get("input") is not None else usage.get("promptTokens")
    out = usage.get("output") if usage.get("output") is not None else usage.get("completionTokens")
    inp = int(inp) if isinstance(inp, (int, float)) else None
    out = int(out) if isinstance(out, (int, float)) else None
    return inp, out


def _build_span(obs: dict, parent_override: Optional[str]) -> Span:
    span_id = obs.get("id")
    trace_id = obs.get("traceId")
    if not span_id or not trace_id:
        raise ValueError("observation missing id/traceId")
    parent_id = parent_override if parent_override is not None else obs.get("parentObservationId")
    start_ns = iso_to_ns(obs.get("startTime")) or 0
    end_ns = iso_to_ns(obs.get("endTime")) or start_ns
    duration_ms = max(0.0, (end_ns - start_ns) / 1_000_000)
    level = (obs.get("level") or "DEFAULT").upper()
    status_code = StatusCode.ERROR if level == "ERROR" else StatusCode.UNSET

    attrs: dict = {}
    obs_type = (obs.get("type") or "").upper()
    if obs_type == "GENERATION":
        model = obs.get("model")
        attrs["gen_ai.operation.name"] = "chat"
        if model:
            attrs["gen_ai.request.model"] = model
            attrs["gen_ai.response.model"] = model
        inp_tok, out_tok = _usage_tokens(obs.get("usage"))
        if inp_tok is not None:
            attrs["gen_ai.usage.input_tokens"] = inp_tok
        if out_tok is not None:
            attrs["gen_ai.usage.output_tokens"] = out_tok
        if obs.get("calculatedTotalCost") is not None:
            attrs["_langfuse.calculated_cost"] = obs["calculatedTotalCost"]

    input_text = _stringify(obs.get("input"))
    output_text = _stringify(obs.get("output"))
    if input_text is not None:
        attrs["gen_ai.prompt"] = input_text
    if output_text is not None:
        attrs["gen_ai.completion"] = output_text
    _, _, content_present = extract_content(attrs, ())

    return Span(
        span_id=str(span_id), parent_id=str(parent_id) if parent_id else None, trace_id=str(trace_id),
        name=obs.get("name") or obs_type or "observation", kind=obs_type, start_ns=start_ns, end_ns=end_ns,
        duration_ms=duration_ms, status_code=status_code, status_message=obs.get("statusMessage"),
        attrs=attrs, events=(), resource_attrs={}, content_present=content_present,
    )


def _load_document(path: Path) -> Any:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def parse_langfuse_file(path: Path) -> Iterator[tuple[Optional[Span], Optional[SkipRecord]]]:
    source = str(path)
    try:
        doc = _load_document(path)
    except (json.JSONDecodeError, RecursionError) as e:
        # RecursionError: a deeply nested document (e.g. 100k nested arrays)
        # blows Python's recursion limit inside the stdlib decoder itself;
        # degrade the same way malformed JSON does, never crash uncaught.
        yield None, SkipRecord(source_file=source, line=None, reason=f"invalid JSON: {e}")
        return

    if isinstance(doc, list):
        observations = doc
        traces = []
    elif isinstance(doc, dict):
        observations = doc.get("observations", []) or []
        traces = doc.get("traces", []) or []
    else:
        yield None, SkipRecord(source_file=source, line=None, reason="unrecognized Langfuse document shape")
        return

    # A trace whose root observation was not exported gets a synthetic root
    # span, keyed off the trace object, so any observation left dangling
    # (no parent, or a parent id not present in this export) still has
    # somewhere to anchor for downstream "surfaced to root" detectors.
    known_ids = {obs.get("id") for obs in observations if isinstance(obs, dict) and obs.get("id")}
    trace_has_root_obs: dict[str, bool] = {}
    for obs in observations:
        if isinstance(obs, dict) and not obs.get("parentObservationId"):
            trace_has_root_obs[obs.get("traceId")] = True

    synthetic_roots: dict[str, str] = {}
    for tr in traces:
        if not isinstance(tr, dict):
            continue
        tid = tr.get("id")
        if not tid or trace_has_root_obs.get(tid):
            continue
        root_id = f"lf-root-{tid}"
        synthetic_roots[tid] = root_id
        ts = iso_to_ns(tr.get("timestamp")) or 0
        yield Span(
            span_id=root_id, parent_id=None, trace_id=str(tid), name=tr.get("name") or "trace",
            kind="TRACE", start_ns=ts, end_ns=ts, duration_ms=0.0, status_code=StatusCode.UNSET,
            status_message=None, attrs={}, events=(), resource_attrs={}, content_present=False,
        ), None

    for obs in observations:
        if not isinstance(obs, dict):
            yield None, SkipRecord(source_file=source, line=None, reason="observation is not an object")
            continue
        try:
            pid = obs.get("parentObservationId")
            dangling = not pid or pid not in known_ids
            override = synthetic_roots.get(obs.get("traceId")) if dangling else None
            yield _build_span(obs, override), None
        except Exception as e:  # noqa: BLE001
            yield None, SkipRecord(source_file=source, line=None, reason=str(e))


def sniff_is_langfuse(path: Path) -> bool:
    try:
        with open(path, "r", encoding="utf-8") as f:
            chunk = f.read(65536)
        markers = ("\"observations\"", "\"calculatedTotalCost\"", "\"parentObservationId\"")
        return any(m in chunk for m in markers)
    except OSError:
        return False
