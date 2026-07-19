from ghostspan.detect import d1_swallowed_errors as d1
from ghostspan.ingest.loader import build_trace_set
from tests.helpers import make_span, write_otlp_spans


def test_error_swallowed_root_ok_is_high(tmp_path):
    root = make_span("root", "t1", status="OK")
    child = make_span("child", "t1", parent_id="root", status="ERROR")
    p = write_otlp_spans(tmp_path / "t.jsonl", [root, child])
    ts = build_trace_set([str(p)])
    result = d1.run(ts)
    high = [f for f in result.findings if f.tier.value == "HIGH" and "root status OK" in f.title]
    assert high and high[0].count == 1


def test_error_swallowed_root_unset_is_medium(tmp_path):
    root = make_span("root", "t1", status="UNSET")
    child = make_span("child", "t1", parent_id="root", status="ERROR")
    p = write_otlp_spans(tmp_path / "t.jsonl", [root, child])
    ts = build_trace_set([str(p)])
    result = d1.run(ts)
    medium = [f for f in result.findings if f.tier.value == "MEDIUM"]
    assert medium and medium[0].count == 1


def test_error_that_surfaces_to_root_does_not_fire(tmp_path):
    root = make_span("root", "t1", status="ERROR")
    child = make_span("child", "t1", parent_id="root", status="ERROR")
    p = write_otlp_spans(tmp_path / "t.jsonl", [root, child])
    ts = build_trace_set([str(p)])
    result = d1.run(ts)
    assert result.findings == ()


def test_root_span_error_alone_does_not_fire(tmp_path):
    """A root span IS the trace root; there's nothing above it to swallow into."""
    root = make_span("root", "t1", status="ERROR")
    p = write_otlp_spans(tmp_path / "t.jsonl", [root])
    ts = build_trace_set([str(p)])
    result = d1.run(ts)
    assert result.findings == ()
    assert result.denominator == 0


def test_abandoned_tool_call_gated_when_no_execute_tool_spans(tmp_path):
    root = make_span("root", "t1", attrs={
        "gen_ai.operation.name": "chat", "gen_ai.response.finish_reasons": ["tool_calls"],
    })
    p = write_otlp_spans(tmp_path / "t.jsonl", [root])
    ts = build_trace_set([str(p)])
    result = d1.run(ts)
    assert result.status.value == "PARTIAL"
    assert "execute_tool" in result.reason


def test_abandoned_tool_call_fires_when_gated_open_and_no_followup(tmp_path):
    gen = make_span("gen", "t1", attrs={
        "gen_ai.operation.name": "chat", "gen_ai.response.finish_reasons": ["tool_calls"],
    })
    # Another trace has a real execute_tool span, proving tools ARE instrumented.
    other_root = make_span("other", "t2", attrs={"gen_ai.operation.name": "execute_tool"})
    p = write_otlp_spans(tmp_path / "t.jsonl", [gen, other_root])
    ts = build_trace_set([str(p)])
    result = d1.run(ts)
    abandoned = [f for f in result.findings if "Abandoned" in f.title]
    assert abandoned and abandoned[0].count == 1


def test_abandoned_tool_call_does_not_fire_when_followup_exists(tmp_path):
    gen = make_span(
        "gen", "t1", start_ns=1_000_000_000, duration_ns=100_000_000,
        attrs={"gen_ai.operation.name": "chat", "gen_ai.response.finish_reasons": ["tool_calls"]},
    )
    tool = make_span("tool", "t1", start_ns=2_000_000_000, attrs={"gen_ai.operation.name": "execute_tool"})
    p = write_otlp_spans(tmp_path / "t.jsonl", [gen, tool])
    ts = build_trace_set([str(p)])
    result = d1.run(ts)
    abandoned = [f for f in result.findings if "Abandoned" in f.title]
    assert not abandoned
