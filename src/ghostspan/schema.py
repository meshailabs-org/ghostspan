"""Internal normalized schema. Frozen dataclasses everywhere: ingest builds
these once, detectors only ever read them. Optional fields are Optional on
purpose: presence or absence drives coverage accounting, never an assumed
value."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from functools import cached_property
from typing import Optional

# Operation names that make a span a "generation" (an LLM call) per the OTel
# gen_ai semantic conventions.
GENERATION_OPERATIONS = frozenset(
    {"chat", "text_completion", "generate_content", "completion"}
)
TOOL_OPERATIONS = frozenset({"execute_tool"})


class StatusCode(str, Enum):
    UNSET = "UNSET"
    OK = "OK"
    ERROR = "ERROR"


@dataclass(frozen=True)
class SpanEvent:
    name: str
    time_ns: int
    attrs: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Span:
    span_id: str
    parent_id: Optional[str]
    trace_id: str
    name: str
    kind: str
    start_ns: int
    end_ns: int
    duration_ms: float
    status_code: StatusCode
    status_message: Optional[str]
    attrs: dict = field(default_factory=dict)
    events: tuple[SpanEvent, ...] = ()
    resource_attrs: dict = field(default_factory=dict)
    content_present: bool = False

    def has_exception_event(self) -> bool:
        return any(e.name == "exception" for e in self.events)

    def exception_type(self) -> Optional[str]:
        for e in self.events:
            if e.name == "exception":
                t = e.attrs.get("exception.type")
                if t:
                    return str(t)
        return None


@dataclass(frozen=True)
class Generation:
    """Typed, read-only view over a gen_ai span. Built on demand via
    from_span(); never stored on Trace itself."""

    span_id: str
    trace_id: str
    system: Optional[str]
    req_model: Optional[str]
    resp_model: Optional[str]
    operation: Optional[str]
    input_tokens: Optional[int]
    output_tokens: Optional[int]
    finish_reasons: Optional[tuple[str, ...]]
    max_tokens: Optional[int]
    temperature: Optional[float]
    input_hash: Optional[str]
    output_hash: Optional[str]
    input_text: Optional[str]
    output_text: Optional[str]
    cost_estimate: Optional[float]
    status_code: StatusCode = StatusCode.UNSET

    @property
    def model(self) -> Optional[str]:
        return self.resp_model or self.req_model

    @staticmethod
    def is_generation_span(span: Span) -> bool:
        op = span.attrs.get("gen_ai.operation.name")
        if op in GENERATION_OPERATIONS:
            return True
        return "gen_ai.request.model" in span.attrs or "gen_ai.response.model" in span.attrs


@dataclass(frozen=True)
class ToolCall:
    """Typed view over an execute_tool span."""

    span_id: str
    trace_id: str
    tool_name: Optional[str]
    args: Optional[str]
    output: Optional[str]
    status_code: StatusCode

    @staticmethod
    def is_tool_span(span: Span) -> bool:
        op = span.attrs.get("gen_ai.operation.name")
        if op in TOOL_OPERATIONS:
            return True
        return "gen_ai.tool.name" in span.attrs


@dataclass(frozen=True)
class Trace:
    trace_id: str
    spans: tuple[Span, ...]
    root_span_ids: tuple[str, ...]
    start_ns: int
    end_ns: int

    @cached_property
    def by_id(self) -> dict[str, Span]:
        return {s.span_id: s for s in self.spans}

    @cached_property
    def children(self) -> dict[Optional[str], tuple[Span, ...]]:
        out: dict[Optional[str], list[Span]] = {}
        for s in self.spans:
            out.setdefault(s.parent_id, []).append(s)
        return {k: tuple(v) for k, v in out.items()}

    def ancestors(self, span: Span) -> Optional[tuple[Span, ...]]:
        """Walk from `span` up to the trace root. Returns None if the
        parent_id chain cycles back on itself (structurally invalid input)
        instead of reaching a genuine root -- there is no well-defined root
        in that case, and callers must not mistake an arbitrary
        cycle-break point for one."""
        out = []
        cur = span
        seen = {cur.span_id}
        while cur.parent_id and cur.parent_id in self.by_id:
            parent = self.by_id[cur.parent_id]
            if parent.span_id in seen:
                return None
            out.append(parent)
            seen.add(parent.span_id)
            cur = parent
        return tuple(out)


@dataclass(frozen=True)
class SkipRecord:
    source_file: str
    line: Optional[int]
    reason: str


@dataclass(frozen=True)
class Coverage:
    """The one dataset-wide fact a detector gate actually needs (D1's
    abandoned-tool-call sub-signal). D5's content-mode decision is made per
    span now, not dataset-wide, so it lives on Span.content_present instead.
    Per-file parse accounting lives in TraceSet.skipped instead of being
    duplicated here; per-detector RAN/PARTIAL/SKIPPED accounting lives on
    DetectorResult."""

    has_execute_tool_spans: bool = False


@dataclass(frozen=True)
class TraceSet:
    traces: tuple[Trace, ...]
    source_files: tuple[str, ...]
    format_detected: str
    span_count: int
    trace_count: int
    generation_count: int
    time_range: tuple[Optional[int], Optional[int]]
    models: tuple[str, ...]
    systems: tuple[str, ...]
    coverage: Coverage
    skipped: tuple[SkipRecord, ...]

    def all_spans(self):
        for t in self.traces:
            yield from t.spans
