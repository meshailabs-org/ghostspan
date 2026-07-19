from ghostspan.detect import d7_latency_anomalies as d7
from ghostspan.ingest.loader import build_trace_set
from tests.helpers import make_span, write_otlp_spans


def _gen(i, duration_ns, model="m"):
    return make_span(f"s{i}", f"t{i}", duration_ns=duration_ns, attrs={
        "gen_ai.operation.name": "chat", "gen_ai.request.model": model,
    })


def test_below_min_samples_reports_insufficient_volume(tmp_path):
    spans = [_gen(i, 100_000_000) for i in range(10)]
    p = write_otlp_spans(tmp_path / "t.jsonl", spans)
    ts = build_trace_set([str(p)])
    result = d7.run(ts)
    assert result.status.value == "PARTIAL"


def test_slow_outlier_flagged(tmp_path):
    spans = [_gen(i, 100_000_000) for i in range(95)]  # 100ms
    for j, dur in enumerate((5_000_000_000, 6_000_000_000, 7_000_000_000, 8_000_000_000, 9_000_000_000)):
        spans.append(_gen(95 + j, dur))
    p = write_otlp_spans(tmp_path / "t.jsonl", spans)
    ts = build_trace_set([str(p)])
    result = d7.run(ts, min_samples=30)
    hits = [f for f in result.findings if "slow" in f.title]
    assert hits and hits[0].count >= 1


def test_leave_one_out_threshold_flags_outlier_at_n30(tmp_path):
    """Same D6/D7 threshold bug as test_d6, verified for D7's duration path."""
    spans = [_gen(i, 100_000_000) for i in range(29)]  # 100ms
    spans.append(_gen(29, 10_000_000_000))  # 10s
    p = write_otlp_spans(tmp_path / "t.jsonl", spans)
    ts = build_trace_set([str(p)])
    result = d7.run(ts, min_samples=30)
    hits = [f for f in result.findings if "slow" in f.title]
    assert hits and hits[0].count == 1


def test_timeout_flagged_separately_no_gate(tmp_path):
    span = make_span("s0", "t0", events=[{"name": "exception", "attrs": {"exception.type": "TimeoutError"}}])
    p = write_otlp_spans(tmp_path / "t.jsonl", [span])
    ts = build_trace_set([str(p)])
    result = d7.run(ts)
    hits = [f for f in result.findings if f.title == "Timeouts"]
    assert hits and hits[0].count == 1


def test_all_findings_are_info_tier(tmp_path):
    span = make_span("s0", "t0", events=[{"name": "exception", "attrs": {"exception.type": "DeadlineExceeded"}}])
    p = write_otlp_spans(tmp_path / "t.jsonl", [span])
    ts = build_trace_set([str(p)])
    result = d7.run(ts)
    assert all(f.tier.value == "INFO" for f in result.findings)
