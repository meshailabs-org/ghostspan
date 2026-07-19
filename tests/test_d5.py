from ghostspan.detect import d5_retry_loops as d5
from ghostspan.ingest.loader import build_trace_set
from tests.helpers import make_span, write_otlp_spans


def _call(i, parent_id, start_ns, input_text="hello", status="OK", duration_ns=100_000_000, model="m",
          with_content=True):
    attrs = {
        "gen_ai.operation.name": "chat", "gen_ai.request.model": model,
        "gen_ai.usage.output_tokens": 5, "gen_ai.usage.input_tokens": 5,
    }
    if with_content:
        attrs["gen_ai.prompt"] = input_text
        attrs["gen_ai.completion"] = "resp"
    return make_span(f"s{i}", "t1", parent_id=parent_id, start_ns=start_ns, duration_ns=duration_ns,
                      attrs=attrs, status=status)


def test_identical_sequential_repeats_fire(tmp_path):
    root = make_span("root", "t1")
    calls = [_call(i, "root", start_ns=i * 1_000_000_000) for i in range(1, 4)]
    p = write_otlp_spans(tmp_path / "t.jsonl", [root] + calls)
    ts = build_trace_set([str(p)])
    result = d5.run(ts)
    hits = [f for f in result.findings if "retry loop" in f.title]
    assert hits and hits[0].count == 1


def test_react_loop_with_different_inputs_does_not_fire(tmp_path):
    """Negative FP: a legitimate ReAct-style loop where each call has a
    genuinely different input must not be mistaken for a retry loop."""
    root = make_span("root", "t1")
    calls = [
        _call(i, "root", start_ns=i * 1_000_000_000, input_text=f"step {i} of the plan")
        for i in range(1, 4)
    ]
    p = write_otlp_spans(tmp_path / "t.jsonl", [root] + calls)
    ts = build_trace_set([str(p)])
    result = d5.run(ts)
    assert result.findings == ()


def test_parallel_fan_out_does_not_fire(tmp_path):
    """Negative FP: identical signature but overlapping time intervals is
    parallel fan-out, not a sequential retry, and must never fire."""
    root = make_span("root", "t1")
    calls = [
        _call(i, "root", start_ns=1_000_000_000, duration_ns=5_000_000_000)
        for i in range(1, 4)
    ]
    p = write_otlp_spans(tmp_path / "t.jsonl", [root] + calls)
    ts = build_trace_set([str(p)])
    result = d5.run(ts)
    assert result.findings == ()


def test_two_repeats_fire_only_with_a_failure(tmp_path):
    root = make_span("root", "t1")
    ok_calls = [_call(i, "root", start_ns=i * 1_000_000_000) for i in range(1, 3)]
    p = write_otlp_spans(tmp_path / "t.jsonl", [root] + ok_calls)
    ts = build_trace_set([str(p)])
    result = d5.run(ts)
    assert result.findings == ()  # 2 identical OK repeats, no failure: below the >=3 bar


def test_two_repeats_with_error_fires(tmp_path):
    root = make_span("root", "t1")
    calls = [
        _call(1, "root", start_ns=1_000_000_000, status="OK"),
        _call(2, "root", start_ns=2_000_000_000, status="ERROR"),
    ]
    p = write_otlp_spans(tmp_path / "t.jsonl", [root] + calls)
    ts = build_trace_set([str(p)])
    result = d5.run(ts)
    hits = [f for f in result.findings if "retry loop" in f.title]
    assert hits and hits[0].count == 1


def test_degraded_mode_requires_failure_to_fire(tmp_path):
    root = make_span("root", "t1")
    calls = [_call(i, "root", start_ns=i * 1_000_000_000, with_content=False) for i in range(1, 4)]
    p = write_otlp_spans(tmp_path / "t.jsonl", [root] + calls)
    ts = build_trace_set([str(p)])
    result = d5.run(ts)
    assert result.status.value == "PARTIAL"
    assert result.findings == ()  # 3 clean OK repeats, no content, no failure: degraded mode needs one


def test_degraded_mode_fires_with_a_failure(tmp_path):
    root = make_span("root", "t1")
    calls = [
        _call(1, "root", start_ns=1_000_000_000, with_content=False, status="OK"),
        _call(2, "root", start_ns=2_000_000_000, with_content=False, status="ERROR"),
    ]
    p = write_otlp_spans(tmp_path / "t.jsonl", [root] + calls)
    ts = build_trace_set([str(p)])
    result = d5.run(ts)
    hits = [f for f in result.findings if "retry loop" in f.title]
    assert hits and "degraded mode" in hits[0].rule
