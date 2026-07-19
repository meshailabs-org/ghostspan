from ghostspan.ingest.loader import build_trace_set
from ghostspan.schema import StatusCode
from tests.helpers import make_span, wrap_request, write_otlp_jsonl, write_otlp_spans


def test_basic_parse_counts(tmp_path):
    span = make_span("s1", "t1", attrs={"gen_ai.system": "anthropic", "gen_ai.operation.name": "chat",
                                         "gen_ai.request.model": "claude-sonnet-5"})
    p = write_otlp_spans(tmp_path / "traces.jsonl", [span])
    ts = build_trace_set([str(p)])
    assert ts.format_detected == "otlp"
    assert ts.trace_count == 1
    assert ts.span_count == 1
    assert ts.generation_count == 1
    assert ts.models == ("claude-sonnet-5",)
    assert ts.systems == ("anthropic",)


def test_jsonl_streams_multiple_requests(tmp_path):
    req1 = wrap_request([make_span("s1", "t1")])
    req2 = wrap_request([make_span("s2", "t2")])
    p = write_otlp_jsonl(tmp_path / "traces.jsonl", [req1, req2])
    ts = build_trace_set([str(p)])
    assert ts.trace_count == 2
    assert ts.span_count == 2


def test_malformed_line_is_skipped_not_fatal(tmp_path):
    import json

    good = wrap_request([make_span("s1", "t1")])
    path = tmp_path / "traces.jsonl"
    with open(path, "w") as f:
        f.write(json.dumps(good) + "\n")
        f.write("{not valid json\n")
    ts = build_trace_set([str(path)])
    assert ts.span_count == 1
    assert len(ts.skipped) == 1
    assert "malformed" in ts.skipped[0].reason or "invalid" in ts.skipped[0].reason


def test_span_missing_ids_is_skipped(tmp_path):
    good = make_span("s1", "t1")
    bad = {"name": "no-ids"}  # missing spanId/traceId entirely
    p = write_otlp_spans(tmp_path / "traces.jsonl", [good, bad])
    ts = build_trace_set([str(p)])
    assert ts.span_count == 1
    assert len(ts.skipped) == 1


def test_status_code_and_exception_event(tmp_path):
    span = make_span(
        "s1", "t1", status="ERROR", status_message="boom",
        events=[{"name": "exception", "attrs": {"exception.type": "TimeoutError"}}],
    )
    p = write_otlp_spans(tmp_path / "traces.jsonl", [span])
    ts = build_trace_set([str(p)])
    s = ts.traces[0].spans[0]
    assert s.status_code == StatusCode.ERROR
    assert s.status_message == "boom"
    assert s.has_exception_event()
    assert s.exception_type() == "TimeoutError"


def test_missing_attribute_never_becomes_assumed_value(tmp_path):
    """A generation span with no token usage attrs must report None tokens,
    never a guessed 0 or similar (invariant 1 in the spec)."""
    span = make_span("s1", "t1", attrs={"gen_ai.operation.name": "chat", "gen_ai.request.model": "x"})
    p = write_otlp_spans(tmp_path / "traces.jsonl", [span])
    ts = build_trace_set([str(p)])
    from ghostspan.detect.views import generation_from_span

    gen = generation_from_span(ts.traces[0].spans[0])
    assert gen.input_tokens is None
    assert gen.output_tokens is None
    assert gen.finish_reasons is None


def test_finish_reasons_array_value(tmp_path):
    span = make_span("s1", "t1", attrs={
        "gen_ai.operation.name": "chat", "gen_ai.request.model": "x",
        "gen_ai.response.finish_reasons": ["length"],
    })
    p = write_otlp_spans(tmp_path / "traces.jsonl", [span])
    ts = build_trace_set([str(p)])
    from ghostspan.detect.views import generation_from_span

    gen = generation_from_span(ts.traces[0].spans[0])
    assert gen.finish_reasons == ("length",)
