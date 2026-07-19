"""JSON renderer. Always structural + already-redacted: raw span content
never appears here regardless of any flag, by construction, so the output
is safe to share (e.g. an aggregate write-up) without re-review."""

from __future__ import annotations

from ghostspan.report.common import format_time_range


def _finding_dict(detector_name: str, f) -> dict:
    return {
        "detector_id": f.detector_id, "detector_name": detector_name, "title": f.title,
        "tier": f.tier.value, "count": f.count, "rate": f.rate, "group": f.group, "rule": f.rule,
        "gating": f.gating,
        "examples": [{"trace_id": e.trace_id, "span_id": e.span_id, "note": e.note} for e in f.examples],
    }


def _coverage_dict(dr) -> dict:
    return {
        "detector_id": dr.detector_id, "name": dr.name, "status": dr.status.value,
        "denominator": dr.denominator, "reason": dr.reason,
    }


def render_json(report) -> dict:
    ts = report.trace_set
    findings = [_finding_dict(name, f) for name, f in report.all_findings]
    coverage = [_coverage_dict(dr) for dr in report.detector_results]
    return {
        "tool": "ghostspan",
        "vendor": "MeshAI Labs",
        "local_only": True,
        "version": report.version,
        "source_files": list(ts.source_files),
        "format_detected": ts.format_detected,
        "trace_count": ts.trace_count,
        "span_count": ts.span_count,
        "generation_count": ts.generation_count,
        "time_range": format_time_range(ts.time_range),
        "models": list(ts.models),
        "systems": list(ts.systems),
        "coverage": coverage,
        "findings": findings,
    }
