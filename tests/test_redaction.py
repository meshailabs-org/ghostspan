from click.testing import CliRunner

from ghostspan.cli import main
from ghostspan.redact import compile_patterns, redact_snippet
from tests.helpers import make_span, write_otlp_spans

SECRET_OUTPUT = "call me at contact@example.com or use token sk-abcdefghijklmnopqrstuvwxyz123456"


def _empty_completion_with_secret(tmp_path):
    """A D1 swallowed-error finding whose flagged span carries content, so
    there is something real for --show-content / --content-in-file to reveal."""
    root = make_span("root", "t1", status="OK")
    child = make_span("child", "t1", parent_id="root", status="ERROR",
                       attrs={"gen_ai.completion": SECRET_OUTPUT})
    return write_otlp_spans(tmp_path / "t.jsonl", [root, child])


def test_raw_content_never_in_terminal_by_default(tmp_path):
    p = _empty_completion_with_secret(tmp_path)
    result = CliRunner().invoke(main, [str(p), "--no-file"])
    assert result.exit_code == 0
    assert "contact@example.com" not in result.output
    assert "sk-abcdefghijklmnopqrstuvwxyz123456" not in result.output


def test_raw_content_never_in_markdown_by_default(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    p = _empty_completion_with_secret(tmp_path)
    CliRunner().invoke(main, [str(p)])
    report = (tmp_path / "silent-failure-report.md").read_text()
    assert "contact@example.com" not in report
    assert "sk-abcdefghijklmnopqrstuvwxyz123456" not in report


def test_raw_content_never_in_json_regardless_of_flags(tmp_path):
    p = _empty_completion_with_secret(tmp_path)
    result = CliRunner().invoke(main, [str(p), "--no-file", "--json", "--show-content"])
    assert "contact@example.com" not in result.output
    assert "sk-abcdefghijklmnopqrstuvwxyz123456" not in result.output


def test_show_content_reveals_redacted_snippet_in_terminal(tmp_path):
    p = _empty_completion_with_secret(tmp_path)
    result = CliRunner().invoke(main, [str(p), "--no-file", "--show-content"])
    assert "content:" in result.output
    assert "contact@example.com" not in result.output  # email still redacted
    assert "[REDACTED]" in result.output


def test_content_in_file_reveals_redacted_snippet_in_markdown(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    p = _empty_completion_with_secret(tmp_path)
    CliRunner().invoke(main, [str(p), "--content-in-file"])
    report = (tmp_path / "silent-failure-report.md").read_text()
    assert "content:" in report
    assert "[REDACTED]" in report


def test_show_content_alone_does_not_leak_into_markdown(tmp_path, monkeypatch):
    """--show-content is terminal-only; the markdown file needs the
    separate --content-in-file opt-in even when --show-content is set."""
    monkeypatch.chdir(tmp_path)
    p = _empty_completion_with_secret(tmp_path)
    CliRunner().invoke(main, [str(p), "--show-content"])
    report = (tmp_path / "silent-failure-report.md").read_text()
    assert "content:" not in report


def test_builtin_patterns_redact_email_and_token():
    patterns = compile_patterns()
    out = redact_snippet(SECRET_OUTPUT, patterns, 200)
    assert "contact@example.com" not in out
    assert "sk-abcdefghijklmnopqrstuvwxyz123456" not in out
    assert "[REDACTED]" in out


def test_max_content_chars_truncates():
    patterns = compile_patterns()
    out = redact_snippet("hello world, this is plain unredactable prose. " * 5, patterns, 50)
    assert len(out) <= 50 + len("...[truncated]")
    assert out.endswith("...[truncated]")


def test_custom_redact_pattern():
    patterns = compile_patterns(("SECRETWORD",))
    out = redact_snippet("this has SECRETWORD in it", patterns, 200)
    assert "SECRETWORD" not in out
