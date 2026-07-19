from ghostspan.detect import d6_cost_anomalies as d6
from ghostspan.ingest.loader import build_trace_set
from tests.helpers import make_span, write_otlp_spans


def _gen(i, input_tokens, output_tokens, model="claude-sonnet-5"):
    return make_span(f"s{i}", f"t{i}", attrs={
        "gen_ai.operation.name": "chat", "gen_ai.request.model": model,
        "gen_ai.usage.input_tokens": input_tokens, "gen_ai.usage.output_tokens": output_tokens,
    })


def test_below_min_samples_reports_insufficient_volume(tmp_path):
    spans = [_gen(i, 100, 100) for i in range(10)]
    p = write_otlp_spans(tmp_path / "t.jsonl", spans)
    ts = build_trace_set([str(p)])
    result = d6.run(ts)
    assert result.status.value == "PARTIAL"
    assert "insufficient volume" in result.reason


def test_outlier_flagged_above_min_samples(tmp_path):
    spans = [_gen(i, 100, 100) for i in range(95)]
    for j, total in enumerate((50_000, 60_000, 70_000, 80_000, 90_000)):
        spans.append(_gen(95 + j, total // 2, total - total // 2))
    p = write_otlp_spans(tmp_path / "t.jsonl", spans)
    ts = build_trace_set([str(p)])
    result = d6.run(ts, min_samples=30)
    hits = [f for f in result.findings if "expensive" in f.title]
    assert hits and hits[0].count >= 1


def test_leave_one_out_threshold_flags_outlier_at_n30(tmp_path):
    """Regression for the D6/D7 threshold bug: nearest-rank p99 with a
    strict '>' comparison could never fire for group sizes 30-51, because
    the single most extreme point IS the p99 point (comparing itself to
    itself). n=30, 29 typical calls + one wildly larger one, must flag it."""
    spans = [_gen(i, 50, 50) for i in range(29)]  # 100 total tokens each
    spans.append(_gen(29, 5000, 5000))  # 10000 total tokens
    p = write_otlp_spans(tmp_path / "t.jsonl", spans)
    ts = build_trace_set([str(p)])
    result = d6.run(ts, min_samples=30)
    hits = [f for f in result.findings if "expensive" in f.title]
    assert hits and hits[0].count == 1


def test_known_model_gets_cost_estimate(tmp_path):
    spans = [_gen(i, 1000, 1000, model="claude-sonnet-5") for i in range(5)]
    p = write_otlp_spans(tmp_path / "t.jsonl", spans)
    ts = build_trace_set([str(p)])
    result = d6.run(ts)
    top = [f for f in result.findings if "costliest" in f.title]
    assert top and top[0].count > 0


def test_unknown_model_is_tokens_only(tmp_path):
    spans = [_gen(i, 1000, 1000, model="totally-unknown-model-xyz") for i in range(5)]
    p = write_otlp_spans(tmp_path / "t.jsonl", spans)
    ts = build_trace_set([str(p)])
    result = d6.run(ts)
    no_cost = [f for f in result.findings if f.title == "No cost estimate available"]
    assert no_cost


def test_price_map_overrides_bundled_table(tmp_path):
    spans = [_gen(i, 1000, 1000, model="my-custom-model") for i in range(5)]
    p = write_otlp_spans(tmp_path / "t.jsonl", spans)
    ts = build_trace_set([str(p)])
    price_map = {"my-custom-model": (1.0, 1.0)}  # $1/1k tokens both ways: $1 in + $1 out per call
    result = d6.run(ts, price_map=price_map)
    top = [f for f in result.findings if "costliest" in f.title]
    assert top
    assert any(abs(float(ex.note.strip("$")) - 2.0) < 1e-6 for ex in top[0].examples)
