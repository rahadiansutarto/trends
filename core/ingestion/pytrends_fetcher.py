"""Google Trends fetcher using pytrends (no browser, no bot-detection risk).

pytrends makes authenticated HTTP calls using a cookie session, which Google
does not block the way it blocks headless Playwright browsers.

Returns the same schema objects as the rest of the pipeline so nothing else
needs to change.
"""

from __future__ import annotations

import os
import time
from collections.abc import Sequence

from pytrends.request import TrendReq

from core.ingestion.schemas import (
    RankedKeyword,
    RankedList,
    RelatedQueriesDefault,
    RelatedQueriesResponse,
    TimelineDefault,
    TimelineEntry,
    WidgetDataResponse,
)

_BREAKOUT_SENTINEL = "Breakout"


def _to_ranked_keyword(query: str, raw_value: int | str, formatted_change: str = "") -> RankedKeyword:
    """Convert a pytrends row into a RankedKeyword."""
    if raw_value == _BREAKOUT_SENTINEL or str(raw_value).lower() == "breakout":
        return RankedKeyword(
            query=query,
            value=0,
            formatted_value=_BREAKOUT_SENTINEL,
            formatted_change=formatted_change,
        )
    value = int(raw_value)
    # Rising queries: value is a percentage increase, format as "+N%"
    formatted = f"+{value}%" if formatted_change == "" and value > 100 else str(value)
    return RankedKeyword(
        query=query,
        value=value,
        formatted_value=formatted,
        formatted_change=formatted_change,
    )


def _build_related_response(
    rq_data: dict,
    keywords: list[str],
) -> RelatedQueriesResponse | None:
    """Merge per-keyword related queries into a single RelatedQueriesResponse.

    pytrends returns separate top/rising query lists per keyword. We merge
    them into one combined ranked list (deduplicated, highest value wins for
    top; union for rising) to match our single-response schema.
    """
    top_merged: dict[str, RankedKeyword] = {}
    rising_merged: dict[str, RankedKeyword] = {}

    for kw in keywords:
        kw_data = rq_data.get(kw)
        if not kw_data:
            continue

        top_df = kw_data.get("top")
        if top_df is not None and not top_df.empty:
            for _, row in top_df.iterrows():
                q = str(row["query"])
                v = row["value"]
                existing = top_merged.get(q)
                kw_obj = _to_ranked_keyword(q, v)
                if existing is None or kw_obj.value > existing.value:
                    top_merged[q] = kw_obj

        rising_df = kw_data.get("rising")
        if rising_df is not None and not rising_df.empty:
            for _, row in rising_df.iterrows():
                q = str(row["query"])
                v = row["value"]
                kw_obj = _to_ranked_keyword(q, v)
                # Breakouts always win; otherwise keep highest value.
                existing = rising_merged.get(q)
                if existing is None or kw_obj.is_breakout() or kw_obj.value > existing.value:
                    rising_merged[q] = kw_obj

    if not top_merged and not rising_merged:
        return None

    top_list = sorted(top_merged.values(), key=lambda k: -k.value)
    rising_list = sorted(
        rising_merged.values(),
        key=lambda k: (0 if k.is_breakout() else -k.value),
    )

    return RelatedQueriesResponse(
        default=RelatedQueriesDefault(
            ranked_list=[
                RankedList(ranked_keyword=top_list),
                RankedList(ranked_keyword=rising_list),
            ]
        )
    )


def _build_timeseries_response(
    iot_df,  # pandas DataFrame
    keywords: list[str],
) -> WidgetDataResponse | None:
    """Convert an interest_over_time DataFrame to a WidgetDataResponse."""
    if iot_df is None or iot_df.empty:
        return None

    present_keywords = [kw for kw in keywords if kw in iot_df.columns]
    if not present_keywords:
        return None

    entries: list[TimelineEntry] = []
    for ts, row in iot_df.iterrows():
        values = [max(0, min(100, int(row[kw]))) for kw in present_keywords]
        entries.append(
            TimelineEntry(
                time=str(int(ts.timestamp())),
                formatted_time=ts.strftime("%b %-d, %Y"),
                value=values,
                has_data=[v > 0 for v in values],
                formatted_value=[str(v) for v in values],
            )
        )

    return WidgetDataResponse(default=TimelineDefault(timeline_data=entries))


def fetch_trends_sync(
    keywords: Sequence[str],
    geo: str,
    category_id: int,
    timeframe: str = "today 3-m",
    *,
    retries: int = 5,
    backoff_s: float = 30.0,
) -> tuple[list[WidgetDataResponse], RelatedQueriesResponse | None]:
    """Fetch Google Trends data using pytrends (synchronous).

    Args:
        keywords:    Search terms (max 5).
        geo:         ISO country code, e.g. "ID", "PH".
        category_id: Trends category ID, e.g. 44.
        timeframe:   Date range string, e.g. "today 3-m".
        retries:     Number of attempts on rate-limit errors.
        backoff_s:   Seconds to wait between retries.

    Returns:
        (timeseries_responses, related_queries_response)
    """
    kw_list = list(keywords)
    last_exc: Exception | None = None

    for attempt in range(1, retries + 1):
        try:
            # Do not pass retries/backoff_factor — pytrends uses the old
            # urllib3 Retry API (method_whitelist) which was removed in urllib3 ≥1.26.
            # Our own retry loop above handles transient failures.
            nid = os.getenv("GOOGLE_NID_COOKIE", "")
            requests_args = (
                {"headers": {"Cookie": f"NID={nid}"}} if nid else {}
            )
            pt = TrendReq(hl="en-US", tz=360, timeout=(10, 25), requests_args=requests_args)
            pt.build_payload(
                kw_list=kw_list,
                cat=category_id,
                timeframe=timeframe,
                geo=geo.upper(),
                gprop="",
            )

            iot_df = pt.interest_over_time()
            rq_data = pt.related_queries()

            timeseries: list[WidgetDataResponse] = []
            ts_response = _build_timeseries_response(iot_df, kw_list)
            if ts_response:
                timeseries.append(ts_response)

            related = _build_related_response(rq_data, kw_list)
            return timeseries, related

        except Exception as exc:
            last_exc = exc
            print(f"      [pytrends] attempt {attempt}/{retries} failed: {exc}")
            if attempt < retries:
                wait = int(backoff_s)
                print(f"               Retrying in {wait}s (Ctrl+C to abort) ...")
                # Tick in 1s increments so Ctrl+C is responsive
                for _ in range(wait):
                    time.sleep(1)
                backoff_s *= 2  # exponential backoff

    raise RuntimeError(f"pytrends rate-limited after {retries} attempts") from last_exc


async def fetch_trends(
    keywords: Sequence[str],
    geo: str,
    category_id: int,
    timeframe: str = "today 3-m",
    **_kwargs: object,
) -> tuple[list[WidgetDataResponse], RelatedQueriesResponse | None]:
    """Async wrapper around fetch_trends_sync for use in the async pipeline."""
    import asyncio

    return await asyncio.to_thread(
        fetch_trends_sync, keywords, geo, category_id, timeframe
    )
