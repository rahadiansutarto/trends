"""Pydantic schemas for Google Trends widgetdata API responses.

Google's widgetdata endpoint has two quirks we defend against here:
  1. Responses are prefixed with the XSSI guard string )]}'\\n before the JSON.
  2. The `formattedValue` field is normally a numeric string ("45") but becomes
     the literal string "Breakout" for explosive week-over-week growth.

A single Google Trends page load fires several widgetdata requests, each with a
different structure. This module covers two:

  WidgetDataResponse      — interest-over-time (timelineData)
  RelatedQueriesResponse  — top and rising queries (rankedList)

Use `parse_widgetdata_body()` to auto-detect which type a raw body is.
"""

from __future__ import annotations

import json
from typing import Literal, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

XSSI_PREFIX = ")]}'\"" [:-1]  # )]}'  — slice avoids multi-char escape confusion

# A trend interest value is either an integer 0-100 or the "Breakout" sentinel.
InterestValue = Union[int, Literal["Breakout"]]

_BREAKOUT = "Breakout"


def _parse_interest_value(raw: str) -> InterestValue:
    """Convert a single formattedValue string to a typed InterestValue."""
    if raw == _BREAKOUT:
        return _BREAKOUT
    try:
        parsed = int(raw)
    except ValueError as exc:
        raise ValueError(f"Unexpected trend value string: {raw!r}") from exc
    if not 0 <= parsed <= 100:
        raise ValueError(f"Interest value {parsed} is outside the expected [0, 100] range")
    return parsed


class TimelineEntry(BaseModel):
    """One time-bucket in a Google Trends interest-over-time series."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="ignore",  # forward-compatible: ignore fields added by Google later
    )

    time: str = Field(description="Unix timestamp as a string")
    formatted_time: str = Field(description="Human-readable date label, e.g. 'Jun 15, 2025'")
    value: list[int] = Field(description="Raw 0–100 interest scores, one per keyword")
    has_data: list[bool] = Field(description="Whether each keyword had data in this bucket")
    formatted_value: list[str] = Field(
        description="String representations of values; may include 'Breakout'"
    )

    @field_validator("formatted_value", mode="after")
    @classmethod
    def _no_blank_values(cls, v: list[str]) -> list[str]:
        if any(not item.strip() for item in v):
            raise ValueError("formatted_value contains one or more blank entries")
        return v

    @field_validator("value", mode="after")
    @classmethod
    def _values_in_range(cls, v: list[int]) -> list[int]:
        out_of_range = [x for x in v if not 0 <= x <= 100]
        if out_of_range:
            raise ValueError(f"Raw interest values out of [0, 100]: {out_of_range}")
        return v

    def interest_values(self) -> list[InterestValue]:
        """Parse formatted_value strings into typed InterestValue instances."""
        return [_parse_interest_value(s) for s in self.formatted_value]


class TimelineDefault(BaseModel):
    """The 'default' block inside a widgetdata response."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="ignore",
    )

    timeline_data: list[TimelineEntry] = Field(default_factory=list)
    averages: list[int] = Field(default_factory=list)


class WidgetDataResponse(BaseModel):
    """Top-level schema for a single Google Trends widgetdata API response."""

    model_config = ConfigDict(extra="ignore")

    default: TimelineDefault

    @classmethod
    def from_raw_body(cls, body: str) -> WidgetDataResponse:
        """Parse a raw widgetdata response body.

        Strips Google's XSSI prefix (')]}'\\n') before deserialising JSON.
        """
        stripped = body.lstrip()
        if stripped.startswith(XSSI_PREFIX):
            stripped = stripped[len(XSSI_PREFIX):]
        return cls.model_validate(json.loads(stripped))


# ---------------------------------------------------------------------------
# Related Queries schemas
# ---------------------------------------------------------------------------

class RankedKeyword(BaseModel):
    """A single entry in a Top or Rising queries list."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="ignore",
    )

    query: str
    value: int = Field(
        description=(
            "Relative score 0–100 for Top queries; "
            "percentage increase for Rising queries."
        )
    )
    formatted_value: str = Field(
        description="'100' for top; '+450%' or 'Breakout' for rising."
    )
    # Week-over-week change — present on Top queries ("+10%", "No change", "-10%"),
    # absent on Rising queries. Defaults to empty string when not returned by Google.
    formatted_change: str = ""
    has_data: bool = True
    link: str = ""

    def is_breakout(self) -> bool:
        """Return True when this query has explosive growth (>5000% increase)."""
        return self.formatted_value == _BREAKOUT


class RankedList(BaseModel):
    """One bucket of ranked queries (either Top or Rising)."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="ignore",
    )

    ranked_keyword: list[RankedKeyword] = Field(default_factory=list)


class RelatedQueriesDefault(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="ignore",
    )

    # Google always returns exactly two buckets: [0] = Top, [1] = Rising.
    ranked_list: list[RankedList] = Field(default_factory=list)


class RelatedQueriesResponse(BaseModel):
    """Top-level schema for a Google Trends related-queries widgetdata response."""

    model_config = ConfigDict(extra="ignore")

    default: RelatedQueriesDefault

    def top_queries(self) -> list[RankedKeyword]:
        """Return the Top queries bucket (relative score 0–100)."""
        if not self.default.ranked_list:
            return []
        return self.default.ranked_list[0].ranked_keyword

    def rising_queries(self) -> list[RankedKeyword]:
        """Return the Rising queries bucket (% increase or Breakout)."""
        if len(self.default.ranked_list) < 2:
            return []
        return self.default.ranked_list[1].ranked_keyword

    @classmethod
    def from_raw_body(cls, body: str) -> RelatedQueriesResponse:
        stripped = body.lstrip()
        if stripped.startswith(XSSI_PREFIX):
            stripped = stripped[len(XSSI_PREFIX):]
        return cls.model_validate(json.loads(stripped))


# ---------------------------------------------------------------------------
# Dispatcher
# ---------------------------------------------------------------------------

def _strip_xssi(body: str) -> dict:
    stripped = body.lstrip()
    if stripped.startswith(XSSI_PREFIX):
        stripped = stripped[len(XSSI_PREFIX):]
    return json.loads(stripped)


def parse_widgetdata_body(
    body: str,
) -> WidgetDataResponse | RelatedQueriesResponse:
    """Parse a raw widgetdata body into the correct response type.

    Detects the response type by inspecting the 'default' block:
      - 'timelineData'  → WidgetDataResponse
      - 'rankedList'    → RelatedQueriesResponse

    Raises ValueError for unrecognised response shapes.
    """
    data = _strip_xssi(body)
    default = data.get("default", {})

    if "timelineData" in default:
        return WidgetDataResponse.model_validate(data)
    if "rankedList" in default:
        return RelatedQueriesResponse.model_validate(data)

    raise ValueError(
        f"Unrecognised widgetdata response shape. "
        f"Top-level 'default' keys: {list(default.keys())}"
    )
