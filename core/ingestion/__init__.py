"""Data ingestion stage for Open Claw Agent."""

from core.ingestion.fetcher import build_trends_url, fetch_trends
from core.ingestion.schemas import (
    InterestValue,
    RankedKeyword,
    RelatedQueriesResponse,
    WidgetDataResponse,
    parse_widgetdata_body,
)

__all__ = [
    "InterestValue",
    "RankedKeyword",
    "RelatedQueriesResponse",
    "WidgetDataResponse",
    "build_trends_url",
    "fetch_trends",
    "parse_widgetdata_body",
]
