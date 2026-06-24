"""Persist pipeline results to a permanent, append-only dataset and a report.

Layout
------
data/
  related_queries.csv   — appended each run; one row per top/rising query
  timeseries.csv        — appended each run; one row per (phrase × time-bucket)

reports/
  latest_report.md      — overwritten each run with the current analytical summary

Running the pipeline multiple times (daily/weekly) builds up both CSVs over
time so you can track trends historically. The report always reflects the
latest run.
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path

from core.analysis.signal_detector import TrendSignals
from core.analysis.strategist import StrategyReport
from core.ingestion.schemas import WidgetDataResponse

_ROOT = Path(__file__).parent.parent.parent
_DATA_DIR = _ROOT / "data"
_REPORTS_DIR = _ROOT / "reports"

_RELATED_CSV = _DATA_DIR / "related_queries.csv"
_TIMESERIES_CSV = _DATA_DIR / "timeseries.csv"
_REPORT_MD = _REPORTS_DIR / "latest_report.md"

_RELATED_HEADERS = [
    "run_timestamp",
    "geo",
    "original_product",
    "generalized_terms",
    "query_type",
    "rank",
    "query",
    "score",
    "formatted_value",
    "change",
]

_TIMESERIES_HEADERS = [
    "run_timestamp",
    "geo",
    "original_product",
    "generalized_term",
    "time_bucket",
    "formatted_time",
    "score",
]


def _ensure_dirs() -> None:
    _DATA_DIR.mkdir(parents=True, exist_ok=True)
    _REPORTS_DIR.mkdir(parents=True, exist_ok=True)


def _csv_writer(path: Path, headers: list[str]):
    """Open path in append mode; write headers only when the file is new."""
    is_new = not path.exists() or path.stat().st_size == 0
    fh = path.open("a", newline="", encoding="utf-8")
    writer = csv.writer(fh)
    if is_new:
        writer.writerow(headers)
    return fh, writer


def _append_related_queries(
    run_ts: str,
    geo: str,
    product: str,
    phrases: list[str],
    signals_list: list[TrendSignals],
) -> None:
    phrases_str = "; ".join(phrases)
    fh, writer = _csv_writer(_RELATED_CSV, _RELATED_HEADERS)
    try:
        for signals in signals_list:
            for rank, sig in enumerate(signals.top_competitors, start=1):
                writer.writerow([
                    run_ts, geo, product, phrases_str,
                    "top", rank, sig.query, sig.value, sig.formatted_value, sig.change,
                ])
            for rank, sig in enumerate(signals.breakouts, start=1):
                writer.writerow([
                    run_ts, geo, product, phrases_str,
                    "breakout", rank, sig.query, sig.value, sig.formatted_value, sig.change,
                ])
            for rank, sig in enumerate(signals.rising_competitors, start=1):
                writer.writerow([
                    run_ts, geo, product, phrases_str,
                    "rising", rank, sig.query, sig.value, sig.formatted_value, sig.change,
                ])
    finally:
        fh.close()


def _append_timeseries(
    run_ts: str,
    geo: str,
    product: str,
    phrases: list[str],
    timeseries_responses: list[WidgetDataResponse],
) -> None:
    fh, writer = _csv_writer(_TIMESERIES_CSV, _TIMESERIES_HEADERS)
    try:
        for response in timeseries_responses:
            for entry in response.default.timeline_data:
                for idx, score in enumerate(entry.value):
                    phrase = phrases[idx] if idx < len(phrases) else f"phrase_{idx}"
                    writer.writerow([
                        run_ts, geo, product, phrase,
                        entry.time, entry.formatted_time, score,
                    ])
    finally:
        fh.close()


def _write_report(
    product: str,
    geo: str,
    phrases: list[str],
    signals_list: list[TrendSignals],
    reports: list[StrategyReport],
    run_ts: str,
) -> None:
    lines: list[str] = [
        "# Market Intelligence Report",
        "",
        f"**Brand / Product:** {product}  ",
        f"**Region:** {geo}  ",
        f"**Generalized Terms:** {', '.join(f'`{p}`' for p in phrases)}  ",
        f"**Generated:** {run_ts}",
        "",
    ]

    for signals, report in zip(signals_list, reports):
        lines += [
            "---",
            "",
            f"## Strategic Analysis — `{signals.search_term}`",
            "",
            f"### {report.headline}",
            "",
            "### Key Insights",
        ]
        for insight in report.insights:
            lines.append(f"- {insight}")

        lines += ["", "### Recommended Actions"]
        for action in report.actions:
            lines.append(f"- {action}")

        if report.breakout_note:
            lines += ["", "### ⚡ Breakout Alert", f"> {report.breakout_note}"]

        # Top queries table
        if signals.top_competitors:
            lines += ["", "### Top Queries", "| Rank | Query | Score | Change |", "|------|-------|-------|--------|"]
            for i, sig in enumerate(signals.top_competitors, start=1):
                lines.append(f"| {i} | {sig.query} | {sig.formatted_value} | {sig.change or '—'} |")

        # Rising queries table
        rising = signals.breakouts + signals.rising_competitors
        if rising:
            lines += ["", "### Rising Queries", "| Rank | Query | Change |", "|------|-------|--------|"]
            for i, sig in enumerate(rising, start=1):
                lines.append(f"| {i} | {sig.query} | {sig.formatted_value} |")

        # Brand presence
        if signals.brand_mentions:
            lines += ["", "### Brand Mentions in Related Queries"]
            for sig in signals.brand_mentions:
                lines.append(f"- **{sig.query}** ({sig.type.value}, {sig.formatted_value})")

        lines.append("")

    _REPORT_MD.write_text("\n".join(lines), encoding="utf-8")


def save_results(
    product: str,
    geo: str,
    phrases: list[str],
    signals_list: list[TrendSignals],
    reports: list[StrategyReport],
    timeseries_responses: list[WidgetDataResponse],
) -> Path:
    """Append this run's data to the persistent CSVs and refresh the report.

    Args:
        product:               Original product/brand typed by the user.
        geo:                   ISO country/region code, e.g. "ID", "PH".
        phrases:               Generalized search phrases from the LLM.
        signals_list:          Classified signals (one TrendSignals per run).
        reports:               LLM strategy reports (one per TrendSignals).
        timeseries_responses:  WidgetDataResponse objects for timeseries data.

    Returns:
        Path to the reports directory.
    """
    _ensure_dirs()
    run_ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    _append_related_queries(run_ts, geo, product, phrases, signals_list)
    _append_timeseries(run_ts, geo, product, phrases, timeseries_responses)
    _write_report(product, geo, phrases, signals_list, reports, run_ts)

    return _REPORTS_DIR
