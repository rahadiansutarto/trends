"""Classify raw Google Trends related-query data into actionable signals.

This module is purely functional — no LLM calls, no I/O.
It takes a RelatedQueriesResponse and returns structured Signal objects
that the strategist layer can then explain with an LLM.
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, ConfigDict, Field

from core.ingestion.schemas import RankedKeyword, RelatedQueriesResponse


class SignalType(str, Enum):
    BREAKOUT = "breakout"          # >5000% growth — Google shows "Breakout"
    RISING = "rising"              # significant % increase above threshold
    TOP = "top"                    # currently high relative-search-volume
    BRAND_MENTION = "brand_mention"  # user's brand/term found in related queries


class Signal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: SignalType
    query: str
    value: int = Field(description="Raw score: 0-100 for top, % increase for rising")
    formatted_value: str = Field(description="Display string from Google, e.g. '+450%'")
    change: str = Field(
        default="",
        description="Week-over-week change for Top queries, e.g. '+10%', 'No change'. Empty for Rising.",
    )

    def __str__(self) -> str:
        change_part = f" | Δ {self.change}" if self.change else ""
        return f"[{self.type.value.upper()}] {self.query!r} ({self.formatted_value}{change_part})"


class TrendSignals(BaseModel):
    """All signals extracted from one RelatedQueriesResponse."""

    model_config = ConfigDict(extra="forbid")

    search_term: str = Field(description="The generalised term that was queried")
    geo: str = Field(description="Geography code, e.g. 'PH'")

    breakouts: list[Signal] = Field(
        default_factory=list,
        description="Queries with explosive growth flagged as 'Breakout' by Google",
    )
    rising_competitors: list[Signal] = Field(
        default_factory=list,
        description="Rising queries above the percentage threshold",
    )
    top_competitors: list[Signal] = Field(
        default_factory=list,
        description="Top queries by relative search volume",
    )
    brand_mentions: list[Signal] = Field(
        default_factory=list,
        description="Queries containing the brand_hint string",
    )

    @property
    def has_breakouts(self) -> bool:
        return bool(self.breakouts)

    @property
    def brand_present(self) -> bool:
        return bool(self.brand_mentions)

    def summary(self) -> str:
        """Return a compact plain-text summary for logging or LLM prompts."""
        lines: list[str] = [
            f"Search term : {self.search_term!r}",
            f"Geo         : {self.geo}",
            f"Breakouts   : {len(self.breakouts)}",
            f"Rising      : {len(self.rising_competitors)}",
            f"Top queries : {len(self.top_competitors)}",
            f"Brand hits  : {len(self.brand_mentions)}",
        ]
        if self.breakouts:
            lines.append("--- Breakout queries ---")
            lines.extend(f"  {s}" for s in self.breakouts)
        if self.rising_competitors:
            lines.append("--- Rising queries ---")
            lines.extend(f"  {s}" for s in self.rising_competitors[:5])
        if self.top_competitors:
            lines.append("--- Top queries ---")
            lines.extend(f"  {s}" for s in self.top_competitors[:5])
        return "\n".join(lines)


def _keyword_to_signal(kw: RankedKeyword, signal_type: SignalType) -> Signal:
    return Signal(
        type=signal_type,
        query=kw.query,
        value=kw.value,
        formatted_value=kw.formatted_value,
        change=kw.formatted_change,
    )


def detect_signals(
    response: RelatedQueriesResponse,
    search_term: str,
    geo: str,
    *,
    brand_hint: str | None = None,
    rising_threshold: int = 100,
    top_limit: int = 10,
) -> TrendSignals:
    """Classify a RelatedQueriesResponse into typed Signal objects.

    Args:
        response:          Parsed related-queries widgetdata response.
        search_term:       The generalised keyword that was fetched (for context).
        geo:               Geography code used in the fetch (for context).
        brand_hint:        Optional brand name substring to scan for in queries
                           (case-insensitive). E.g. "Vaseline".
        rising_threshold:  Minimum % increase to include in rising_competitors.
                           Breakout queries are always included regardless.
        top_limit:         Maximum number of top-query signals to return.

    Returns:
        TrendSignals with breakouts, rising_competitors, top_competitors,
        and brand_mentions populated.
    """
    breakouts: list[Signal] = []
    rising: list[Signal] = []
    top: list[Signal] = []
    brand: list[Signal] = []

    hint_lower = brand_hint.lower() if brand_hint else None

    for kw in response.rising_queries():
        if kw.is_breakout():
            sig = _keyword_to_signal(kw, SignalType.BREAKOUT)
            breakouts.append(sig)
        elif kw.value >= rising_threshold:
            sig = _keyword_to_signal(kw, SignalType.RISING)
            rising.append(sig)

        if hint_lower and hint_lower in kw.query.lower():
            brand.append(_keyword_to_signal(kw, SignalType.BRAND_MENTION))

    for kw in response.top_queries()[:top_limit]:
        sig = _keyword_to_signal(kw, SignalType.TOP)
        top.append(sig)

        if hint_lower and hint_lower in kw.query.lower():
            brand.append(_keyword_to_signal(kw, SignalType.BRAND_MENTION))

    return TrendSignals(
        search_term=search_term,
        geo=geo,
        breakouts=breakouts,
        rising_competitors=rising,
        top_competitors=top,
        brand_mentions=brand,
    )
