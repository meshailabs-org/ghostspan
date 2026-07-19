from ghostspan.detect.views import generation_from_span
from ghostspan.ingest.loader import build_trace_set
from ghostspan.schema import StatusCode
from tests.helpers import make_observation, write_langfuse


def test_generation_observation_maps_to_generation_view(tmp_path):
    obs = make_observation(
        "o1", "t1", obs_type="GENERATION", model="claude-sonnet-5",
        usage={"input": 100, "output": 50}, input="hi", output="hello",
    )
    p = write_langfuse(tmp_path / "lf.json", [obs])
    ts = build_trace_set([str(p)])
    assert ts.format_detected == "langfuse"
    span = ts.traces[0].spans[0]
    gen = generation_from_span(span)
    assert gen.model == "claude-sonnet-5"
    assert gen.input_tokens == 100
    assert gen.output_tokens == 50


def test_error_level_maps_to_error_status(tmp_path):
    obs = make_observation("o1", "t1", level="ERROR", status_message="failed")
    p = write_langfuse(tmp_path / "lf.json", [obs])
    ts = build_trace_set([str(p)])
    span = ts.traces[0].spans[0]
    assert span.status_code == StatusCode.ERROR
    assert span.status_message == "failed"


def test_calculated_cost_used_when_present(tmp_path):
    obs = make_observation("o1", "t1", model="claude-sonnet-5", usage={"input": 10, "output": 10}, cost=0.0042)
    p = write_langfuse(tmp_path / "lf.json", [obs])
    ts = build_trace_set([str(p)])
    gen = generation_from_span(ts.traces[0].spans[0])
    assert gen.cost_estimate == 0.0042


def test_synthetic_root_created_when_root_observation_missing(tmp_path):
    """Neither observation in this trace has an absent parentObservationId
    (the true root simply wasn't exported): both dangle off an id that
    isn't in the export, so both should reparent onto the synthetic root."""
    o1 = make_observation("o1", "t1", parent_id="uncaptured-root-id")
    o2 = make_observation("o2", "t1", parent_id="o1")
    trace_obj = {"id": "t1", "name": "my-trace", "timestamp": "2026-01-01T00:00:00Z"}
    p = write_langfuse(tmp_path / "lf.json", [o1, o2], traces=[trace_obj])
    ts = build_trace_set([str(p)])
    trace = ts.traces[0]
    assert len(trace.root_span_ids) == 1
    root = trace.by_id[trace.root_span_ids[0]]
    assert root.name == "my-trace"
    assert root.parent_id is None
    assert trace.by_id["o1"].parent_id == root.span_id
    assert trace.by_id["o2"].parent_id == "o1"


def test_malformed_observation_skipped_not_fatal(tmp_path):
    good = make_observation("o1", "t1")
    bad = {"type": "GENERATION"}  # missing id/traceId
    p = write_langfuse(tmp_path / "lf.json", [good, bad])
    ts = build_trace_set([str(p)])
    assert ts.span_count == 1
    assert len(ts.skipped) == 1


def test_finish_reasons_absent_is_none_not_guessed(tmp_path):
    obs = make_observation("o1", "t1", model="x", usage={"input": 1, "output": 1})
    p = write_langfuse(tmp_path / "lf.json", [obs])
    ts = build_trace_set([str(p)])
    gen = generation_from_span(ts.traces[0].spans[0])
    assert gen.finish_reasons is None
