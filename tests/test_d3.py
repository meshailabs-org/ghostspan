from ghostspan.detect import d3_empty_completions as d3
from ghostspan.ingest.loader import build_trace_set
from tests.helpers import make_span, write_otlp_spans


def _chat_span(i, output_tokens, finish_reasons=("stop",), status="UNSET", output=None):
    attrs = {
        "gen_ai.operation.name": "chat", "gen_ai.request.model": "m",
        "gen_ai.usage.input_tokens": 10, "gen_ai.usage.output_tokens": output_tokens,
        "gen_ai.response.finish_reasons": list(finish_reasons),
    }
    if output is not None:
        attrs["gen_ai.completion"] = output
    return make_span(f"s{i}", f"t{i}", attrs=attrs, status=status)


def test_empty_completion_fires_high(tmp_path):
    p = write_otlp_spans(tmp_path / "t.jsonl", [_chat_span(0, 0)])
    ts = build_trace_set([str(p)])
    result = d3.run(ts)
    hits = [f for f in result.findings if "Empty completion" in f.title]
    assert hits and hits[0].count == 1 and hits[0].tier.value == "HIGH"


def test_missing_output_tokens_exits_denominator(tmp_path):
    span = make_span("s0", "t0", attrs={"gen_ai.operation.name": "chat", "gen_ai.request.model": "m"})
    p = write_otlp_spans(tmp_path / "t.jsonl", [span])
    ts = build_trace_set([str(p)])
    result = d3.run(ts)
    assert result.status.value == "SKIPPED"
    assert result.denominator == 0


def test_pure_tool_call_response_does_not_fire_d3(tmp_path):
    """Negative FP: 0 output tokens but finish_reason is tool_calls, so this
    is a legitimate tool-call turn, not a silent empty-completion failure."""
    span = _chat_span(0, 0, finish_reasons=("tool_calls",))
    p = write_otlp_spans(tmp_path / "t.jsonl", [span])
    ts = build_trace_set([str(p)])
    result = d3.run(ts)
    empty = [f for f in result.findings if "Empty completion" in f.title]
    assert not empty


def test_structured_json_error_envelope_fires(tmp_path):
    span = _chat_span(0, 5, output='{"error": {"type": "rate_limit", "message": "slow down"}}')
    p = write_otlp_spans(tmp_path / "t.jsonl", [span])
    ts = build_trace_set([str(p)])
    result = d3.run(ts)
    hits = [f for f in result.findings if "Structured error" in f.title]
    assert hits and hits[0].count == 1


def test_traceback_signature_fires(tmp_path):
    span = _chat_span(0, 5, output="Traceback (most recent call last):\n  File x")
    p = write_otlp_spans(tmp_path / "t.jsonl", [span])
    ts = build_trace_set([str(p)])
    result = d3.run(ts)
    hits = [f for f in result.findings if "Structured error" in f.title]
    assert hits and hits[0].count == 1


def test_prose_containing_word_error_is_not_matched(tmp_path):
    """Deterministic only: normal prose mentioning 'error' must never fire."""
    span = _chat_span(0, 5, output="I encountered an error while trying that, let me retry.")
    p = write_otlp_spans(tmp_path / "t.jsonl", [span])
    ts = build_trace_set([str(p)])
    result = d3.run(ts)
    hits = [f for f in result.findings if "Structured error" in f.title]
    assert not hits


def test_error_status_span_excluded_from_empty_check(tmp_path):
    span = _chat_span(0, 0, status="ERROR")
    p = write_otlp_spans(tmp_path / "t.jsonl", [span])
    ts = build_trace_set([str(p)])
    result = d3.run(ts)
    empty = [f for f in result.findings if "Empty completion" in f.title]
    assert not empty
