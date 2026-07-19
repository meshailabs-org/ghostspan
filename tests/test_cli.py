import json
import re

from click.testing import CliRunner

from ghostspan.cli import main
from tests.helpers import make_span, write_otlp_spans


def _bad_error_span(tmp_path, name="t.jsonl"):
    root = make_span("root", "t1", status="OK")
    child = make_span("child", "t1", parent_id="root", status="ERROR")
    return write_otlp_spans(tmp_path / name, [root, child])


def test_no_paths_is_usage_error():
    result = CliRunner().invoke(main, [])
    assert result.exit_code == 2


def test_zero_parseable_spans_is_input_error(tmp_path):
    p = tmp_path / "empty.jsonl"
    p.write_text("not json at all\n")
    result = CliRunner().invoke(main, [str(p), "--no-file"])
    assert result.exit_code == 3


def test_clean_scan_exits_zero(tmp_path):
    root = make_span("root", "t1", status="OK")
    p = write_otlp_spans(tmp_path / "t.jsonl", [root])
    result = CliRunner().invoke(main, [str(p), "--no-file"])
    assert result.exit_code == 0


def test_findings_never_fail_by_default(tmp_path):
    p = _bad_error_span(tmp_path)
    result = CliRunner().invoke(main, [str(p), "--no-file"])
    assert result.exit_code == 0


def test_fail_on_high_breaches_with_high_finding(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    p = _bad_error_span(tmp_path)
    result = CliRunner().invoke(main, [str(p), "--no-file", "--fail-on", "high"])
    assert result.exit_code == 1


def test_fail_on_high_does_not_breach_clean_scan(tmp_path):
    root = make_span("root", "t1", status="OK")
    p = write_otlp_spans(tmp_path / "t.jsonl", [root])
    result = CliRunner().invoke(main, [str(p), "--no-file", "--fail-on", "high"])
    assert result.exit_code == 0


def test_markdown_report_written_by_default(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    root = make_span("root", "t1", status="OK")
    p = write_otlp_spans(tmp_path / "t.jsonl", [root])
    result = CliRunner().invoke(main, [str(p)])
    assert result.exit_code == 0
    assert (tmp_path / "silent-failure-report.md").exists()


def test_no_file_skips_markdown(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    root = make_span("root", "t1", status="OK")
    p = write_otlp_spans(tmp_path / "t.jsonl", [root])
    result = CliRunner().invoke(main, [str(p), "--no-file"])
    assert result.exit_code == 0
    assert not (tmp_path / "silent-failure-report.md").exists()


def test_out_renames_report(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    root = make_span("root", "t1", status="OK")
    p = write_otlp_spans(tmp_path / "t.jsonl", [root])
    result = CliRunner().invoke(main, [str(p), "--out", "custom.md"])
    assert result.exit_code == 0
    assert (tmp_path / "custom.md").exists()


def test_json_to_stdout(tmp_path):
    p = _bad_error_span(tmp_path)
    result = CliRunner().invoke(main, [str(p), "--no-file", "--json"])
    assert result.exit_code == 0
    # The JSON payload is the last chunk of stdout, after the rich terminal report.
    # Its top-level "{" is the only one with zero indentation (json.dumps indent=2).
    text = result.output
    start = re.search(r"^\{$", text, re.MULTILINE).start()
    payload = json.loads(text[start:])
    assert payload["tool"] == "ghostspan"
    assert any(f["detector_id"] == "D1" for f in payload["findings"])


def test_json_to_file(tmp_path):
    p = _bad_error_span(tmp_path)
    out = tmp_path / "out.json"
    result = CliRunner().invoke(main, [str(p), "--no-file", "--json", str(out)])
    assert result.exit_code == 0
    payload = json.loads(out.read_text())
    assert payload["vendor"] == "MeshAI Labs"


def test_version_flag():
    result = CliRunner().invoke(main, ["--version"])
    assert result.exit_code == 0
    assert "ghostspan" in result.output
