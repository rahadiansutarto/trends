"""Persist pipeline results to a permanent, append-only dataset and a report.

Layout
------
data/
  related_queries.csv    — appended each run; one row per top/rising query
                           Columns mirror Google Trends' Related Queries export.
  interest_over_time.csv — appended each run; one row per (keyword × week)
                           Columns mirror Google Trends' Interest Over Time export.

reports/
  latest_report.md       — overwritten each run with the current analytical summary

Column reference
----------------
interest_over_time.csv:
  pulled_date     UTC date when the pipeline collected the data
  geo             ISO country code (e.g. ID, PH, US)
  original_product  Brand / product typed by the user
  keyword         Generalised search phrase used in the query
  date            Week start date in YYYY-MM-DD (matches Google Trends CSV export)
  week_label      Human-readable range shown in Google Trends UI (e.g. "Jun 1 - Jun 7, 2025")
  interest_score  Relative popularity score 0–100 (100 = peak interest)

related_queries.csv:
  pulled_date     UTC date when the pipeline collected the data
  geo             ISO country code
  original_product  Brand / product
  keywords_searched  All generalised phrases used in this run (semicolon-separated)
  query_type      "top" or "rising"  (breakout is a sub-type of rising)
  rank            Position within the top/rising list
  query           The related search query string
  interest_score  Relative 0–100 score (top queries only; blank for rising)
  growth_pct      Growth label: "+350%" or "Breakout" (rising); blank for top
  wow_change      Week-over-week change label: "+5%", "No change" (top only; blank for rising)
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
_TIMESERIES_CSV = _DATA_DIR / "interest_over_time.csv"
_REPORT_MD = _REPORTS_DIR / "latest_report.md"

# Column headers aligned with Google Trends CSV exports
_RELATED_HEADERS = [
    "pulled_date",
    "geo",
    "original_product",
    "keywords_searched",
    "query_type",       # "top" | "rising"
    "rank",
    "query",
    "interest_score",   # 0-100 relative score (top only)
    "growth_pct",       # "+350%" | "Breakout" (rising only)
    "wow_change",       # week-over-week change string (top only)
]

_TIMESERIES_HEADERS = [
    "pulled_date",
    "geo",
    "original_product",
    "keyword",          # the generalised search phrase
    "date",             # YYYY-MM-DD (week start, matches Google Trends CSV export)
    "week_label",       # human-readable range, e.g. "Jun 1 - Jun 7, 2025"
    "interest_score",   # 0-100 relative popularity
]


def _ensure_dirs() -> None:
    _DATA_DIR.mkdir(parents=True, exist_ok=True)
    _REPORTS_DIR.mkdir(parents=True, exist_ok=True)


def _csv_writer(path: Path, headers: list[str]):
    """Open path in append mode; write headers only when the file is new/empty.

    If the existing file uses old headers (legacy run), the new headers are
    NOT re-written — data will append with mismatched columns. Delete the old
    file to start fresh with the updated schema.
    """
    is_new = not path.exists() or path.stat().st_size == 0
    fh = path.open("a", newline="", encoding="utf-8")
    writer = csv.writer(fh)
    if is_new:
        writer.writerow(headers)
    return fh, writer


def _unix_to_date(unix_str: str) -> str:
    """Convert a Unix timestamp string to YYYY-MM-DD (Google Trends export format)."""
    try:
        return datetime.fromtimestamp(int(unix_str), tz=timezone.utc).strftime("%Y-%m-%d")
    except (ValueError, OSError):
        return unix_str  # fall back to raw value if parsing fails


def _append_related_queries(
    pulled_date: str,
    geo: str,
    product: str,
    phrases: list[str],
    signals_list: list[TrendSignals],
) -> None:
    keywords_searched = "; ".join(phrases)
    fh, writer = _csv_writer(_RELATED_CSV, _RELATED_HEADERS)
    try:
        for signals in signals_list:
            # Top queries: interest_score = relative 0-100, growth_pct = blank
            for rank, sig in enumerate(signals.top_competitors, start=1):
                writer.writerow([
                    pulled_date, geo, product, keywords_searched,
                    "top", rank, sig.query,
                    sig.value,   # interest_score
                    "",          # growth_pct (not applicable for top)
                    sig.change,  # wow_change
                ])
            # Rising queries (including breakouts): interest_score = blank, growth_pct = "+N%" | "Breakout"
            all_rising = signals.breakouts + signals.rising_competitors
            for rank, sig in enumerate(all_rising, start=1):
                writer.writerow([
                    pulled_date, geo, product, keywords_searched,
                    "rising", rank, sig.query,
                    "",                  # interest_score (not applicable for rising)
                    sig.formatted_value, # growth_pct: "+30800%" or "Breakout"
                    "",                  # wow_change (not applicable for rising)
                ])
    finally:
        fh.close()


def _append_timeseries(
    pulled_date: str,
    geo: str,
    product: str,
    phrases: list[str],
    timeseries_responses: list[WidgetDataResponse],
) -> None:
    fh, writer = _csv_writer(_TIMESERIES_CSV, _TIMESERIES_HEADERS)
    try:
        for response in timeseries_responses:
            for entry in response.default.timeline_data:
                date_str = _unix_to_date(entry.time)
                for idx, score in enumerate(entry.value):
                    keyword = phrases[idx] if idx < len(phrases) else f"keyword_{idx}"
                    writer.writerow([
                        pulled_date, geo, product, keyword,
                        date_str,             # date: YYYY-MM-DD
                        entry.formatted_time, # week_label
                        score,                # interest_score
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
    now = datetime.now(timezone.utc)
    pulled_date = now.strftime("%Y-%m-%d")
    run_ts = now.strftime("%Y-%m-%dT%H:%M:%SZ")

    _append_related_queries(pulled_date, geo, product, phrases, signals_list)
    _append_timeseries(pulled_date, geo, product, phrases, timeseries_responses)
    _write_report(product, geo, phrases, signals_list, reports, run_ts)

    return _REPORTS_DIR
