"""One regression test per numbered fix from the Python-correctness /
security review. See git log for the corresponding fix commit."""

from __future__ import annotations

import json
import time

from click.testing import CliRunner

from ghostspan.detect import d1_swallowed_errors as d1
from ghostspan.detect import d5_retry_loops as d5
from ghostspan.ingest.loader import build_trace_set
from ghostspan.redact import compile_patterns, redact_snippet
from ghostspan.cli import main
from ghostspan.pricing import load_price_map
from tests.helpers import make_span, write_otlp_spans


# --- Fix 1: D5 content_mode must be decided per span, not dataset-wide ----

def test_fix1_uncaptured_tool_retries_do_not_fire_when_another_trace_has_content(tmp_path):
    # Trace A: unrelated generation WITH captured content, so the dataset
    # as a whole is not "zero content everywhere".
    trace_a = make_span("a1", "trace-a", attrs={
        "gen_ai.operation.name": "chat", "gen_ai.request.model": "m",
        "gen_ai.prompt": "hello", "gen_ai.completion": "hi",
    })
    # Trace B: 3 sequential calls to the same tool, each with genuinely
    # different (but uncaptured -- no gen_ai.prompt attr at all) args, zero
    # errors. Before the fix, all 3 collapsed to signature (name, tool,
    # None) under the dataset-wide content_mode and fired unconditionally.
    root_b = make_span("broot", "trace-b")
    tool_calls = [
        make_span(f"b{i}", "trace-b", parent_id="broot", start_ns=i * 1_000_000_000,
                  attrs={"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": "search"})
        for i in range(3)
    ]
    p = write_otlp_spans(tmp_path / "t.jsonl", [trace_a, root_b] + tool_calls)
    ts = build_trace_set([str(p)])
    result = d5.run(ts)
    assert result.findings == ()


# --- Fix 2: RecursionError on deeply nested JSON must never be uncaught ---

def test_fix2_nested_array_bomb_exits_cleanly_never_a_traceback(tmp_path):
    # A single line of 100k nested arrays: sniff_is_otlp calls json.loads on
    # exactly this line, which previously raised an uncaught RecursionError.
    bomb = ("[" * 100_000) + ("]" * 100_000)
    p = tmp_path / "bomb.jsonl"
    p.write_text(bomb, encoding="utf-8")
    result = CliRunner().invoke(main, [str(p), "--no-file"])
    assert result.exit_code == 3
    assert result.exception is None or isinstance(result.exception, SystemExit)


# --- Fix 3: see tests/test_d6.py::test_leave_one_out_threshold_flags_outlier_at_n30
# and tests/test_d7.py::test_leave_one_out_threshold_flags_outlier_at_n30 ---


# --- Fix 4: --config TOML keys must translate to Click's param names -----

def test_fix4_config_out_key_writes_custom_report_path(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "ghostspan.toml").write_text('out = "custom.md"\n')
    root = make_span("root", "t1", status="OK")
    p = write_otlp_spans(tmp_path / "t.jsonl", [root])
    result = CliRunner().invoke(main, [str(p), "--config", "ghostspan.toml"])
    assert result.exit_code == 0
    assert (tmp_path / "custom.md").exists()


def test_fix4_config_unknown_key_is_a_usage_error(tmp_path):
    (tmp_path / "bad.toml").write_text('not_a_real_flag = "x"\n')
    root = make_span("root", "t1", status="OK")
    p = write_otlp_spans(tmp_path / "t.jsonl", [root])
    result = CliRunner().invoke(main, [str(p), "--config", str(tmp_path / "bad.toml"), "--no-file"])
    assert result.exit_code == 2


# --- Fix 5: ReDoS in the redaction email pattern --------------------------

def test_fix5_adversarial_email_like_input_redacts_quickly():
    patterns = compile_patterns()
    adversarial = ("a." * 100_000) + "@"  # ~200KB, no valid email anywhere
    start = time.monotonic()
    redact_snippet(adversarial, patterns, 200)
    elapsed = time.monotonic() - start
    assert elapsed < 1.0


# --- Fix 6: malformed --price-map shapes must be a clean usage error -----

def test_fix6_price_map_list_is_rejected(tmp_path):
    p = tmp_path / "prices.json"
    p.write_text(json.dumps([1, 2, 3]))
    root = make_span("root", "t1", status="OK")
    trace_file = write_otlp_spans(tmp_path / "t.jsonl", [root])
    result = CliRunner().invoke(main, [str(trace_file), "--no-file", "--price-map", str(p)])
    assert result.exit_code == 2


def test_fix6_price_map_non_dict_values_is_rejected(tmp_path):
    p = tmp_path / "prices.json"
    p.write_text(json.dumps({"m": 3.5}))
    root = make_span("root", "t1", status="OK")
    trace_file = write_otlp_spans(tmp_path / "t.jsonl", [root])
    result = CliRunner().invoke(main, [str(trace_file), "--no-file", "--price-map", str(p)])
    assert result.exit_code == 2


def test_fix6_load_price_map_raises_value_error_directly(tmp_path):
    p = tmp_path / "prices.json"
    p.write_text(json.dumps([1, 2, 3]))
    try:
        load_price_map(str(p))
        assert False, "expected ValueError"
    except ValueError:
        pass


# --- Fix 7: --fail-on low must not trip on D6's informational summaries --

def test_fix7_fail_on_low_does_not_trip_on_cost_summaries(tmp_path):
    spans = [
        make_span(f"s{i}", f"t{i}", attrs={
            "gen_ai.operation.name": "chat", "gen_ai.request.model": "claude-sonnet-5",
            "gen_ai.usage.input_tokens": 100, "gen_ai.usage.output_tokens": 100,
        })
        for i in range(5)
    ]
    p = write_otlp_spans(tmp_path / "t.jsonl", spans)
    result = CliRunner().invoke(main, [str(p), "--no-file", "--fail-on", "low"])
    assert result.exit_code == 0


# --- Fix 8: bare `pytest` must be able to collect tests/ (see pyproject
# .toml's [tool.pytest.ini_options] pythonpath = ["."]). Verified by
# running the bare `pytest` binary from the repo root, not a unit test. ---


# --- Fix 9: cyclic parent_id chains must not produce a D1 finding --------

def test_fix9_two_spans_pointing_at_each_other_produce_no_d1_finding(tmp_path):
    a = make_span("a", "t1", parent_id="b", status="ERROR")
    b = make_span("b", "t1", parent_id="a", status="OK")
    p = write_otlp_spans(tmp_path / "t.jsonl", [a, b])
    ts = build_trace_set([str(p)])
    result = d1.run(ts)
    assert result.findings == ()
    assert result.denominator == 0
    assert "cyclic" in (result.reason or "")


# --- Fix 10: non-UTF-8 --config must be a clean usage error, not a raw ---
# UnicodeDecodeError traceback (tomllib/tomli decode before parsing).

def test_fix10_non_utf8_config_is_a_usage_error(tmp_path):
    bad = tmp_path / "bad.toml"
    bad.write_bytes(b'out = "\xff\xfe"\n')
    root = make_span("root", "t1", status="OK")
    p = write_otlp_spans(tmp_path / "t.jsonl", [root])
    result = CliRunner().invoke(main, [str(p), "--config", str(bad), "--no-file"])
    assert result.exit_code == 2
    assert "could not read --config" in result.output
