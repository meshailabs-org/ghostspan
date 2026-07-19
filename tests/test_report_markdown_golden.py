"""Golden snapshot test: a fixed, deterministic TraceSet must always render
to byte-identical markdown. Run with GHOSTSPAN_UPDATE_GOLDEN=1 to
regenerate tests/fixtures/golden_report.md after an intentional change."""

from __future__ import annotations

import os
from pathlib import Path

from ghostspan.detect.runner import run_all
from ghostspan.ingest.loader import build_trace_set
from ghostspan.report.markdown import render_markdown
from ghostspan.report.model import ReportModel
from tests.helpers import make_span, write_otlp_spans

GOLDEN_PATH = Path(__file__).parent / "fixtures" / "golden_report.md"


def _build_fixed_report(tmp_path) -> str:
    root = make_span("root", "trace-golden-1", status="OK", start_ns=1_700_000_000_000_000_000)
    child = make_span(
        "child", "trace-golden-1", parent_id="root", status="ERROR",
        start_ns=1_700_000_000_100_000_000, duration_ns=50_000_000,
    )
    p = write_otlp_spans(tmp_path / "golden.jsonl", [root, child])
    ts = build_trace_set([str(p)])
    detector_results = run_all(ts)
    report = ReportModel(trace_set=ts, detector_results=tuple(detector_results), version="0.1.0-test")
    # The scanned file path is tmp_path-dependent; normalize it to a stable
    # placeholder so the snapshot itself stays deterministic across runs.
    return render_markdown(report).replace(str(p), "<FIXTURE_PATH>/golden.jsonl")


def test_markdown_matches_golden_snapshot(tmp_path):
    actual = _build_fixed_report(tmp_path)
    if os.environ.get("GHOSTSPAN_UPDATE_GOLDEN"):
        GOLDEN_PATH.write_text(actual, encoding="utf-8")
    expected = GOLDEN_PATH.read_text(encoding="utf-8")
    assert actual == expected
