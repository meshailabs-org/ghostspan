from ghostspan.detect import d4_tool_failures as d4
from ghostspan.ingest.loader import build_trace_set
from tests.helpers import make_span, write_otlp_spans


def _tool_span(i, tool_name="search", status="OK"):
    return make_span(
        f"s{i}", f"t{i}", attrs={"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": tool_name},
        status=status,
    )


def test_failure_rate_above_20pct_fires(tmp_path):
    # 20 calls, 5 failures = 25% > 20%.
    spans = [_tool_span(i, status="ERROR" if i < 5 else "OK") for i in range(20)]
    p = write_otlp_spans(tmp_path / "t.jsonl", spans)
    ts = build_trace_set([str(p)])
    result = d4.run(ts)
    hits = [f for f in result.findings if "search" in f.title]
    assert hits and hits[0].count == 5
    assert hits[0].count == max(f.count for f in result.findings)  # ranked by absolute failures


def test_one_of_two_tool_failures_does_not_fire(tmp_path):
    """Negative FP: 1/2 = 50% failure rate, but n=2 is far below the 20-call
    minimum sample size, so this must not fire."""
    spans = [_tool_span(0, status="ERROR"), _tool_span(1, status="OK")]
    p = write_otlp_spans(tmp_path / "t.jsonl", spans)
    ts = build_trace_set([str(p)])
    result = d4.run(ts)
    assert result.findings == ()
    assert result.status.value == "SKIPPED"


def test_no_tool_spans_is_skipped(tmp_path):
    p = write_otlp_spans(tmp_path / "t.jsonl", [make_span("s0", "t0")])
    ts = build_trace_set([str(p)])
    result = d4.run(ts)
    assert result.status.value == "SKIPPED"


def test_structured_error_envelope_counts_as_failure(tmp_path):
    spans = []
    for i in range(20):
        output = '{"error": "boom"}' if i < 6 else "ok"
        spans.append(make_span(
            f"s{i}", f"t{i}",
            attrs={"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": "search",
                   "gen_ai.completion": output},
        ))
    p = write_otlp_spans(tmp_path / "t.jsonl", spans)
    ts = build_trace_set([str(p)])
    result = d4.run(ts)
    hits = [f for f in result.findings if "search" in f.title]
    assert hits and hits[0].count == 6
