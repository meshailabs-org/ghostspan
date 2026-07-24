"""ghostspan CLI. Scan is the only (default) command.

Exit codes: 0 completed (findings never fail the process by default);
1 only with --fail-on breach; 2 usage error; 3 input error (no parseable
spans anywhere)."""

from __future__ import annotations

import json
import sys

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10: tomllib landed in 3.11
    import tomli as tomllib  # type: ignore[no-redef]

from pathlib import Path
from typing import Optional

import click
from rich.console import Console

from ghostspan.__about__ import __version__
from ghostspan.detect.base import Tier
from ghostspan.detect.runner import run_all
from ghostspan.ingest.loader import InputError, build_trace_set
from ghostspan.pricing import load_price_map
from ghostspan.redact import compile_patterns
from ghostspan.report.json_out import render_json
from ghostspan.report.markdown import render_markdown
from ghostspan.report.model import ReportModel
from ghostspan.report.terminal import render_terminal

DEFAULT_REPORT_FILE = "silent-failure-report.md"
_FAIL_ON_FLOOR = {"high": Tier.HIGH, "medium": Tier.MEDIUM, "low": Tier.INFO}


def _load_config(ctx: click.Context, param: click.Parameter, value: Optional[str]):
    if not value:
        return value
    try:
        with open(value, "rb") as f:
            data = tomllib.load(f)
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise click.UsageError(f"could not read --config {value}: {e}")

    # TOML keys are written as the long flag name shown in --help (e.g.
    # "out", "price-map"), which can differ from Click's internal parameter
    # name (--out -> out_path). Click's default_map lookup is keyed by the
    # internal name, so translate through the declared flags before
    # populating it, and reject anything that doesn't match a real flag
    # rather than silently ignoring it.
    flag_to_param = {}
    for p in ctx.command.params:
        for opt in p.opts:
            if opt.startswith("--"):
                flag_to_param[opt[2:]] = p.name

    translated = {}
    for key, val in data.items():
        param_name = flag_to_param.get(key)
        if param_name is None:
            raise click.UsageError(f"unknown key {key!r} in --config {value}")
        translated[param_name] = val

    ctx.default_map = ctx.default_map or {}
    ctx.default_map.update(translated)
    return value


@click.command(context_settings={"help_option_names": ["-h", "--help"]})
@click.argument("paths", nargs=-1, type=click.Path())
@click.option("--format", "fmt", type=click.Choice(["auto", "otlp", "langfuse"]), default="auto",
              help="Force the input format instead of auto-detecting it.")
@click.option("--out", "out_path", type=click.Path(), default=None,
              help=f"Markdown report path (default: {DEFAULT_REPORT_FILE}).")
@click.option("--no-file", is_flag=True, default=False, help="Do not write the markdown report file.")
@click.option("--json", "json_path", is_flag=False, flag_value="-", default=None,
              help="Write structured, already-redacted JSON findings to PATH (or stdout if no PATH given).")
@click.option("--since", default=None, help="Only include spans starting at/after this time ('7d' or ISO 8601).")
@click.option("--until", default=None, help="Only include spans starting at/before this time ('7d' or ISO 8601).")
@click.option("--show-content", is_flag=True, default=False,
              help="Show redacted content snippets in the terminal output only. Default off.")
@click.option("--content-in-file", is_flag=True, default=False,
              help="Also allow redacted content snippets in the markdown file. Default off.")
@click.option("--redact", "redact_patterns", multiple=True,
              help="Extra regex pattern to redact from content snippets. Repeatable.")
@click.option("--max-content-chars", type=int, default=200, help="Max chars per content snippet.")
@click.option("--min-samples", type=int, default=None,
              help="Override the minimum group size used by every rate/statistical detector gate.")
@click.option("--config", type=click.Path(exists=True), is_eager=True, expose_value=False,
              callback=_load_config, help="ghostspan.toml with default values for any option below.")
@click.option("--price-map", "price_map_path", type=click.Path(exists=True), default=None,
              help="JSON file overriding the bundled pricing table for dollar estimates.")
@click.option("--fail-on", type=click.Choice(["high", "medium", "low"]), default=None,
              help="Exit 1 if any finding at/above this tier exists. Default: never fail on findings.")
@click.option("--quiet", is_flag=True, default=False, help="Print a compact terminal summary only.")
@click.option("--no-color", is_flag=True, default=False, help="Disable terminal colors.")
@click.version_option(__version__, "--version", prog_name="ghostspan")
def main(
    paths: tuple[str, ...],
    fmt: str,
    out_path: Optional[str],
    no_file: bool,
    json_path: Optional[str],
    since: Optional[str],
    until: Optional[str],
    show_content: bool,
    content_in_file: bool,
    redact_patterns: tuple[str, ...],
    max_content_chars: int,
    min_samples: Optional[int],
    price_map_path: Optional[str],
    fail_on: Optional[str],
    quiet: bool,
    no_color: bool,
) -> None:
    """Scan OTel / Langfuse trace exports at PATHS for silent failures.

    100% local. No network calls. No telemetry. No API keys.
    """
    if not paths:
        raise click.UsageError("no input paths given (files or directories of *.json/*.jsonl)")

    price_map = None
    if price_map_path:
        try:
            price_map = load_price_map(price_map_path)
        except (OSError, json.JSONDecodeError, ValueError) as e:
            raise click.UsageError(f"could not read --price-map {price_map_path}: {e}")

    try:
        trace_set = build_trace_set(paths, fmt=fmt, since=since, until=until)
    except InputError as e:
        click.echo(f"ghostspan: {e}", err=True)
        sys.exit(3)
    except RecursionError as e:
        # Defense in depth: ingest already degrades deeply nested JSON to
        # SkipRecords, but if anything still bubbles a raw RecursionError up
        # here, it must exit cleanly (3) rather than print a traceback.
        click.echo(f"ghostspan: input too deeply nested to parse: {e}", err=True)
        sys.exit(3)
    except ValueError as e:
        raise click.UsageError(str(e))

    detector_results = run_all(trace_set, price_map=price_map, min_samples=min_samples)
    report = ReportModel(trace_set=trace_set, detector_results=tuple(detector_results), version=__version__)

    console = Console(no_color=no_color, highlight=False)
    redact_compiled = compile_patterns(tuple(redact_patterns))
    render_terminal(
        report, console=console, show_content=show_content, redact_patterns=redact_compiled,
        max_content_chars=max_content_chars, quiet=quiet, no_color=no_color,
    )

    if not no_file:
        report_path = out_path or DEFAULT_REPORT_FILE
        markdown = render_markdown(
            report, content_in_file=content_in_file, redact_patterns=redact_compiled,
            max_content_chars=max_content_chars,
        )
        Path(report_path).write_text(markdown, encoding="utf-8")
        if not quiet:
            console.print(f"\nMarkdown report written to {report_path}")

    if json_path:
        payload = render_json(report)
        text = json.dumps(payload, indent=2)
        if json_path == "-":
            click.echo(text)
        else:
            Path(json_path).write_text(text + "\n", encoding="utf-8")
            if not quiet:
                console.print(f"JSON findings written to {json_path}")

    if fail_on:
        floor = _FAIL_ON_FLOOR[fail_on]
        if report.count_at_or_above(floor) > 0:
            sys.exit(1)

    sys.exit(0)


if __name__ == "__main__":
    main()
