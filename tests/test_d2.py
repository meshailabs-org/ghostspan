from ghostspan.detect import d2_truncation as d2
from ghostspan.ingest.loader import build_trace_set
from tests.helpers import make_span, write_otlp_spans


def _gen_span(i, finish_reason, model="m", max_tokens=None, trace_prefix="t"):
    attrs = {
        "gen_ai.operation.name": "chat", "gen_ai.request.model": model,
        "gen_ai.response.finish_reasons": [finish_reason],
    }
    if max_tokens is not None:
        attrs["gen_ai.request.max_tokens"] = max_tokens
    return make_span(f"s{i}", f"{trace_prefix}{i}", attrs=attrs)


def test_content_filter_always_reported_high(tmp_path):
    spans = [_gen_span(0, "content_filter")]
    p = write_otlp_spans(tmp_path / "t.jsonl", spans)
    ts = build_trace_set([str(p)])
    result = d2.run(ts)
    hits = [f for f in result.findings if "content_filter" in f.title]
    assert hits and hits[0].count == 1 and hits[0].tier.value == "HIGH"


def test_length_rate_above_5pct_in_group_of_20_is_medium(tmp_path):
    # 20 samples, 2 with length (10% > 5%), no max_tokens set -> not downgraded.
    spans = [_gen_span(i, "length" if i < 2 else "stop") for i in range(20)]
    p = write_otlp_spans(tmp_path / "t.jsonl", spans)
    ts = build_trace_set([str(p)])
    result = d2.run(ts)
    hits = [f for f in result.findings if f.title == "Elevated length-truncation rate"]
    assert hits and hits[0].count == 2 and hits[0].tier.value == "MEDIUM"


def test_length_rate_below_20_samples_is_not_gated(tmp_path):
    spans = [_gen_span(i, "length" if i < 2 else "stop") for i in range(10)]
    p = write_otlp_spans(tmp_path / "t.jsonl", spans)
    ts = build_trace_set([str(p)])
    result = d2.run(ts)
    assert result.findings == ()


def test_small_uniform_max_tokens_downgrades_to_info(tmp_path):
    """FP guard: uniformly small max_tokens across the flagged group means
    truncation is likely intentional, not a silent failure."""
    spans = [_gen_span(i, "length" if i < 4 else "stop", max_tokens=64) for i in range(20)]
    p = write_otlp_spans(tmp_path / "t.jsonl", spans)
    ts = build_trace_set([str(p)])
    result = d2.run(ts)
    medium = [f for f in result.findings if f.tier.value == "MEDIUM"]
    info = [f for f in result.findings if "intentional" in f.title]
    assert not medium
    assert info and info[0].count == 4
