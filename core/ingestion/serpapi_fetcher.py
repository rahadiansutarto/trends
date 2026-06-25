"""Google Trends fetcher using SerpAPI.

SerpAPI proxies requests through its own infrastructure, so there are no
bot-detection or rate-limit issues from Google's side. Each run consumes
roughly (1 + len(keywords)) API credits: one for timeseries, one per keyword
for related queries.

Set SERPAPI_API_KEY in your .env file. Free tier: 100 searches/month.
Sign up at https://serpapi.com.
"""

from __future__ import annotations

import os
from collections.abc import Sequence

from serpapi import GoogleSearch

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


def _parse_trend_value(raw: object) -> int:
    """Parse SerpAPI/Google Trends numeric values.

    SerpAPI may return timeseries values as either `extracted_value` or
    display-oriented `value` strings. Prefer the extracted integer when present,
    but support strings like "95", "+450%", "<1", and comma-separated numbers.
    """
    if raw is None:
        return 0
    text = str(raw).strip()
    if text in {"", "<1"}:
        return 0
    text = text.removeprefix("+").removesuffix("%").replace(",", "")
    return int(float(text))


def _to_ranked_keyword(query: str, value: int | str, formatted_change: str = "") -> RankedKeyword:
    if str(value).lower() == "breakout":
        return RankedKeyword(
            query=query,
            value=0,
            formatted_value=_BREAKOUT_SENTINEL,
            formatted_change=formatted_change,
        )
    v = int(value)
    formatted = f"+{v}%" if formatted_change == "" and v > 100 else str(v)
    return RankedKeyword(
        query=query,
        value=v,
        formatted_value=formatted,
        formatted_change=formatted_change,
    )


def _fetch_timeseries(
    keywords: list[str],
    geo: str,
    category_id: int,
    timeframe: str,
    api_key: str,
) -> WidgetDataResponse | None:
    """One SerpAPI call for all keywords — returns interest-over-time."""
    params = {
        "engine": "google_trends",
        "q": ",".join(keywords),
        "date": timeframe,
        "geo": geo.upper(),
        "cat": str(category_id),
        "data_type": "TIMESERIES",
        "api_key": api_key,
    }
    results = GoogleSearch(params).get_dict()
    timeline = results.get("interest_over_time", {}).get("timeline_data", [])
    if not timeline:
        return None

    entries: list[TimelineEntry] = []
    for point in timeline:
        values_raw = point.get("values", [])
        values = [
            _parse_trend_value(v.get("extracted_value", v.get("value", 0)))
            for v in values_raw
        ]
        entries.append(
            TimelineEntry(
                time=str(point.get("timestamp", "")),
                formatted_time=point.get("date", ""),
                value=values,
                has_data=[v > 0 for v in values],
                formatted_value=[str(v) for v in values],
            )
        )

    return WidgetDataResponse(default=TimelineDefault(timeline_data=entries))


def _fetch_related_for_keyword(
    keyword: str,
    geo: str,
    category_id: int,
    timeframe: str,
    api_key: str,
) -> dict:
    """One SerpAPI call for a single keyword — returns related queries dict."""
    params = {
        "engine": "google_trends",
        "q": keyword,
        "date": timeframe,
        "geo": geo.upper(),
        "cat": str(category_id),
        "data_type": "RELATED_QUERIES",
        "api_key": api_key,
    }
    results = GoogleSearch(params).get_dict()
    return results.get("related_queries", {})


def _build_related_response(
    per_keyword: dict[str, dict],
) -> RelatedQueriesResponse | None:
    """Merge per-keyword related queries into one RelatedQueriesResponse."""
    top_merged: dict[str, RankedKeyword] = {}
    rising_merged: dict[str, RankedKeyword] = {}

    for kw_data in per_keyword.values():
        for item in kw_data.get("top", []):
            q = item["query"]
            v = item.get("extracted_value", item.get("value", 0))
            kw_obj = _to_ranked_keyword(q, v)
            existing = top_merged.get(q)
            if existing is None or kw_obj.value > existing.value:
                top_merged[q] = kw_obj

        for item in kw_data.get("rising", []):
            q = item["query"]
            v = item.get("extracted_value", item.get("value", 0))
            kw_obj = _to_ranked_keyword(q, v)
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


def fetch_trends_sync(
    keywords: Sequence[str],
    geo: str,
    category_id: int,
    timeframe: str = "today 3-m",
) -> tuple[list[WidgetDataResponse], RelatedQueriesResponse | None]:
    """Fetch timeseries + related queries from SerpAPI (synchronous).

    API cost: 1 credit (timeseries) + 1 credit per keyword (related queries).
    """
    api_key = os.getenv("SERPAPI_API_KEY", "")
    if not api_key:
        raise RuntimeError(
            "SERPAPI_API_KEY is not set. Add it to your .env file.\n"
            "  Sign up at https://serpapi.com (free tier: 100 searches/month)."
        )

    kw_list = list(keywords)
    print(f"      [serpapi] fetching timeseries for {len(kw_list)} keyword(s) ...", flush=True)
    ts_response = _fetch_timeseries(kw_list, geo, category_id, timeframe, api_key)
    timeseries = [ts_response] if ts_response else []

    per_keyword: dict[str, dict] = {}
    for i, kw in enumerate(kw_list, 1):
        print(f"      [serpapi] fetching related queries {i}/{len(kw_list)}: '{kw}' ...", flush=True)
        per_keyword[kw] = _fetch_related_for_keyword(kw, geo, category_id, timeframe, api_key)

    related = _build_related_response(per_keyword)
    return timeseries, related


async def fetch_trends(
    keywords: Sequence[str],
    geo: str,
    category_id: int,
    timeframe: str = "today 3-m",
    **_kwargs: object,
) -> tuple[list[WidgetDataResponse], RelatedQueriesResponse | None]:
    """Async wrapper around fetch_trends_sync for use in the async pipeline."""
    import asyncio

    return await asyncio.to_thread(fetch_trends_sync, keywords, geo, category_id, timeframe)
