"""Playwright-based Google Trends widgetdata fetcher.

Captures every /trends/api/widgetdata response fired when the Trends
Explore page loads. Each response body is returned as a raw string;
callers are responsible for parsing (e.g. WidgetDataResponse.from_raw_body).
"""

from __future__ import annotations

import asyncio
import sys
import urllib.parse
from collections.abc import Sequence

from playwright.async_api import Response, async_playwright
from playwright_stealth import Stealth

# Note: no trailing slash — the actual Google endpoint is
# /trends/api/widgetdata?... (query string, not a path segment after the slash).
_WIDGETDATA_FRAGMENT = "/trends/api/widgetdata"
_TRENDS_EXPLORE_BASE = "https://trends.google.com/trends/explore"
_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)


def build_trends_url(
    keywords: Sequence[str],
    geo: str,
    category_id: int,
    timeframe: str = "today 3-m",
) -> str:
    """Build a Google Trends Explore URL for the given parameters.

    Args:
        keywords:    Up to 5 search terms (Google Trends limit).
        geo:         ISO 3166-1 alpha-2 country code or region code, e.g. "PH", "US-CA".
        category_id: Google Trends category integer, e.g. 44 (Beauty & Fitness).
        timeframe:   Google Trends date string, e.g. "today 3-m", "now 7-d".
    """
    if not keywords:
        raise ValueError("At least one keyword is required")
    if len(keywords) > 5:
        raise ValueError("Google Trends supports at most 5 keywords per request")

    params = {
        "q": ",".join(keywords),
        "geo": geo.upper(),
        "cat": str(category_id),
        "date": timeframe,
    }
    return f"{_TRENDS_EXPLORE_BASE}?{urllib.parse.urlencode(params)}"


async def fetch_trends(
    keywords: Sequence[str],
    geo: str,
    category_id: int,
    timeframe: str = "today 3-m",
    *,
    headless: bool = True,
    settle_ms: int = 8_000,
    debug: bool = False,
) -> list[str]:
    """Fetch raw widgetdata response bodies from Google Trends.

    Opens the Trends Explore page in a stealth Chromium browser, intercepts
    every widgetdata API response, and returns their raw bodies as strings.
    Typically returns 3-4 bodies per request (timeseries, geo map, related
    topics, related queries).

    Args:
        keywords:    Search terms to compare (max 5).
        geo:         Country or region code, e.g. "PH".
        category_id: Trends category filter, e.g. 44.
        timeframe:   Date range string, e.g. "today 3-m".
        headless:    Run Chromium without a visible window.
        settle_ms:   Extra wait after page load to let widgets fire their requests.
        debug:       Print every response URL to stderr (useful for diagnosing 0 captures).

    Returns:
        Raw response body strings, one per widgetdata endpoint hit.
    """
    url = build_trends_url(keywords, geo, category_id, timeframe)
    if debug:
        print(f"[fetcher] navigating to: {url}", file=sys.stderr)

    captured: list[str] = []
    pending: set[asyncio.Task[None]] = set()

    async def _capture(response: Response) -> None:
        if debug:
            print(f"[fetcher] response: {response.status} {response.url[:120]}", file=sys.stderr)
        if _WIDGETDATA_FRAGMENT not in response.url:
            return
        try:
            body = await response.text()
            captured.append(body)
            if debug:
                print(f"[fetcher] captured widgetdata body ({len(body)} chars)", file=sys.stderr)
        except Exception as exc:
            if debug:
                print(f"[fetcher] failed to read body: {exc}", file=sys.stderr)

    def _schedule(response: Response) -> None:
        task = asyncio.create_task(_capture(response))
        pending.add(task)
        task.add_done_callback(pending.discard)

    async def _continue_route(route) -> None:  # noqa: ANN001
        await route.continue_()

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=headless)
        context = await browser.new_context(locale="en-US", user_agent=_USER_AGENT)
        await Stealth().apply_stealth_async(context)
        # Route only widgetdata requests through (lets all other traffic pass freely).
        await context.route(f"**{_WIDGETDATA_FRAGMENT}**", _continue_route)

        page = await context.new_page()
        page.on("response", _schedule)

        try:
            # "load" waits for the initial HTML + scripts only.
            # Then settle_ms gives the widget JS time to fire its API calls.
            await page.goto(url, wait_until="load", timeout=30_000)
            await page.wait_for_timeout(settle_ms)
        finally:
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            await context.close()
            await browser.close()

    return captured
