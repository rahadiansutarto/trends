"""Capture raw Google Trends widgetdata responses with Playwright.

Usage:
    python scripts/capture_google_trends_widgetdata.py "https://trends.google.com/trends/explore?q=openai"
"""

import argparse
import asyncio
import sys

from playwright.async_api import Response, Route, async_playwright
from playwright_stealth import Stealth

WIDGETDATA_ENDPOINT_FRAGMENT = "/trends/api/widgetdata/"


async def continue_widgetdata_request(route: Route) -> None:
    """Keep intercepted widgetdata requests flowing through the browser."""
    await route.continue_()


async def print_widgetdata_response(response: Response) -> None:
    """Print raw response bodies from Google Trends widgetdata endpoints."""
    if WIDGETDATA_ENDPOINT_FRAGMENT not in response.url:
        return

    try:
        body = await response.text()
    except Exception as exc:
        print(f"Failed to read response from {response.url}: {exc}", file=sys.stderr)
        return

    print(f"\n--- {response.url} ---")
    print(body)


async def capture_widgetdata(trends_url: str, headless: bool) -> None:
    """Open Google Trends and capture raw widgetdata JSON responses."""
    pending_response_tasks: set[asyncio.Task[None]] = set()

    def schedule_response_capture(response: Response) -> None:
        task = asyncio.create_task(print_widgetdata_response(response))
        pending_response_tasks.add(task)
        task.add_done_callback(pending_response_tasks.discard)

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=headless)
        context = await browser.new_context(
            locale="en-US",
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
        )
        await Stealth().apply_stealth_async(context)

        await context.route(
            f"**{WIDGETDATA_ENDPOINT_FRAGMENT}**",
            continue_widgetdata_request,
        )

        page = await context.new_page()
        page.on("response", schedule_response_capture)

        try:
            await page.goto(trends_url, wait_until="networkidle")
            await page.wait_for_timeout(5_000)
        finally:
            if pending_response_tasks:
                await asyncio.gather(*pending_response_tasks, return_exceptions=True)
            await context.close()
            await browser.close()


def parse_args() -> argparse.Namespace:
    """Parse command-line options."""
    parser = argparse.ArgumentParser(
        description="Capture raw JSON from Google Trends widgetdata endpoints.",
    )
    parser.add_argument(
        "url",
        help="Google Trends URL to open, for example https://trends.google.com/trends/explore?q=openai",
    )
    parser.add_argument(
        "--headed",
        action="store_true",
        help="Run Chromium with a visible browser window.",
    )
    return parser.parse_args()


def main() -> None:
    """Run the capture script."""
    args = parse_args()
    asyncio.run(capture_widgetdata(args.url, headless=not args.headed))


if __name__ == "__main__":
    main()
