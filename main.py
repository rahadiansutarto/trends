"""Open Claw Agent — CLI entrypoint.

Usage:
    python main.py "Biore" --geo ID --category 44
    python main.py "Vaseline Skin Moisturizer" --geo PH --category 44 --brand Vaseline
    python main.py "Oat Milk" --geo US --category 71 --timeframe "today 12-m"

Pipeline:
    1. Generalize  — LLM maps the product to 3 broad search phrases.
    2. Fetch       — Playwright captures Google Trends widgetdata.
    3. Detect      — Signal detector classifies top/rising/breakout queries.
    4. Strategize  — LLM explains the "why" and recommends actions.
    5. Save        — Appends rows to data/related_queries.csv and
                     data/timeseries.csv; overwrites reports/latest_report.md.
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from dotenv import load_dotenv

load_dotenv()  # must run before any module that reads os.environ

from core.analysis.categorizer import detect_category
from core.analysis.generalizer import generalize_products
from core.analysis.signal_detector import TrendSignals, detect_signals
from core.analysis.strategist import StrategyReport, generate_strategy
from core.ingestion.pytrends_fetcher import fetch_trends
from core.storage.store import save_results


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Open Claw Agent — AI-powered Google Trends market intelligence.",
    )
    parser.add_argument(
        "product",
        help='Brand or product name to research. E.g. "Biore" or "Vaseline Skin Moisturizer"',
    )
    parser.add_argument(
        "--geo",
        default="PH",
        help="ISO country/region code for Google Trends. E.g. ID, PH, US. Default: PH",
    )
    parser.add_argument(
        "--category",
        type=int,
        default=None,
        help=(
            "Google Trends category ID. 44=Beauty & Fitness, 71=Food & Beverage, 18=Shopping. "
            "Omit to auto-detect from the product name."
        ),
    )
    parser.add_argument(
        "--brand",
        default=None,
        help="Brand name to scan for in related queries. Defaults to the product argument.",
    )
    parser.add_argument(
        "--timeframe",
        default="today 3-m",
        help='Google Trends date range. Default: "today 3-m"',
    )
    return parser.parse_args()


async def run(args: argparse.Namespace) -> None:
    # Brand hint: use --brand if provided, otherwise fall back to the product name.
    brand_hint = args.brand or args.product

    # ------------------------------------------------------------------
    # Step 1: Generalize
    # ------------------------------------------------------------------
    # ── Auto-detect category if not supplied ────────────────────────────
    if args.category is None:
        print(f"\n[0/5] Detecting category for '{args.product}' ...", flush=True)
        category_id, category_label = detect_category(args.product)
        print(f"      → {category_label} (id={category_id})")
    else:
        category_id = args.category
        category_label = f"id={category_id}"

    print(f"\n[1/5] Generalizing '{args.product}' ...", flush=True)
    generalized = generalize_products([args.product])
    if not generalized:
        print("ERROR: Generalizer returned no results.", file=sys.stderr)
        sys.exit(1)

    phrases = generalized[0].search_phrases
    print(f"      Phrases: {phrases}")

    # ------------------------------------------------------------------
    # Step 2: Fetch
    # ------------------------------------------------------------------
    print(f"\n[2/5] Fetching Google Trends via pytrends (geo={args.geo}, cat={category_label}) ...", flush=True)
    try:
        timeseries_responses, related_response = await fetch_trends(
            keywords=phrases,
            geo=args.geo,
            category_id=category_id,
            timeframe=args.timeframe,
        )
    except RuntimeError as exc:
        print(f"\n  ✗  {exc}")
        print("     Google rate-limits repeated requests. Wait 60–120 seconds before trying again.")
        print("     Running many queries back-to-back will always trigger this.")
        sys.exit(1)
    print(f"      Timeseries points: {sum(len(r.default.timeline_data) for r in timeseries_responses)}  "
          f"Related queries: {'yes' if related_response else 'no'}")

    # ------------------------------------------------------------------
    # Step 3: Detect signals
    # ------------------------------------------------------------------
    print("\n[3/5] Detecting signals ...", flush=True)
    if related_response is None:
        print("      NOTE: No related-queries data returned by Google for these terms.")
        print("      Timeseries data will still be saved. Try broader search terms for full analysis.")
        signals_list: list[TrendSignals] = []
        reports: list[StrategyReport] = []
    else:
        # One TrendSignals for the whole run, labelled with the original product.
        signals = detect_signals(
            related_response,
            search_term=args.product,
            geo=args.geo,
            brand_hint=brand_hint,
        )
        signals_list = [signals]

        print(f"      Breakouts: {len(signals.breakouts)}  "
              f"Rising: {len(signals.rising_competitors)}  "
              f"Top: {len(signals.top_competitors)}  "
              f"Brand mentions: {len(signals.brand_mentions)}")

        # ----------------------------------------------------------------
        # Step 4: Strategize
        # ----------------------------------------------------------------
        print("\n[4/5] Generating strategy report (LLM) ...", flush=True)
        report = generate_strategy(signals, args.product)
        reports = [report]
        print(f"      {report.headline}")

    # ------------------------------------------------------------------
    # Step 5: Save
    # ------------------------------------------------------------------
    if not reports:
        print("\n[4/5] Skipping strategy report (no related queries data).", flush=True)

    print("\n[5/5] Saving results ...", flush=True)
    from pathlib import Path
    _ROOT = Path(__file__).parent

    out_dir = save_results(
        product=args.product,
        geo=args.geo,
        phrases=phrases,
        signals_list=signals_list,
        reports=reports,
        timeseries_responses=timeseries_responses,
    )

    # ── Print Related Queries CSV ────────────────────────────────────────
    rq_csv = _ROOT / "data" / "related_queries.csv"
    print(f"\n{'═' * 72}")
    print(f"  RELATED QUERIES  →  {rq_csv}")
    print(f"{'═' * 72}")
    if rq_csv.exists():
        print(rq_csv.read_text(encoding="utf-8").rstrip())
    else:
        print("  (no data yet)")

    # ── Print Timeseries CSV ─────────────────────────────────────────────
    ts_csv = _ROOT / "data" / "timeseries.csv"
    print(f"\n{'═' * 72}")
    print(f"  TIMESERIES  →  {ts_csv}")
    print(f"{'═' * 72}")
    if ts_csv.exists() and ts_csv.stat().st_size > 0:
        lines = ts_csv.read_text(encoding="utf-8").strip().splitlines()
        # Header + last 20 rows (timeseries can be long)
        visible = lines[:1] + lines[max(1, len(lines) - 20):]
        if len(lines) > 21:
            visible.insert(1, f"  … ({len(lines) - 21} earlier rows omitted) …")
        print("\n".join(visible))
    else:
        print("  (no data yet)")

    # ── Print Markdown Report ────────────────────────────────────────────
    report_path = out_dir / "latest_report.md"
    print(f"\n{'═' * 72}")
    print(f"  REPORT  →  {report_path}")
    print(f"{'═' * 72}")
    print(report_path.read_text(encoding="utf-8"))


def main() -> None:
    args = _parse_args()
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        print("\n  Aborted.")
        sys.exit(0)


if __name__ == "__main__":
    main()
