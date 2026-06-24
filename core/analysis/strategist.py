"""LLM-powered strategic analysis of trend signals.

Takes a TrendSignals object and uses an LLM (via instructor) to produce a
structured StrategyReport explaining why competitors are leading and what
the brand should do about it.
"""

from __future__ import annotations

import instructor
from openai import OpenAI
from pydantic import BaseModel, ConfigDict, Field

from core.analysis.signal_detector import TrendSignals

_SYSTEM_PROMPT = (
    "You are a senior market intelligence analyst specializing in consumer goods. "
    "You interpret Google Trends search data to explain why certain products or "
    "terms are gaining traction, and you produce actionable business strategy. "
    "Be specific, be concise, and cite the actual query terms from the data."
)


class StrategyReport(BaseModel):
    """Structured strategic narrative produced by the LLM."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    headline: str = Field(
        description=(
            "One sentence capturing the dominant market dynamic right now "
            "for this category and region."
        )
    )
    insights: list[str] = Field(
        min_length=2,
        max_length=5,
        description=(
            "Specific, evidence-backed reasons why top/rising queries are "
            "outperforming the searched product. Reference actual query terms."
        ),
    )
    actions: list[str] = Field(
        min_length=1,
        max_length=3,
        description=(
            "Concrete next steps the brand should take based on these signals. "
            "Each action must be specific and implementable within 30 days."
        ),
    )
    breakout_note: str | None = Field(
        default=None,
        description=(
            "If any Breakout queries were detected, explain what is likely "
            "driving the explosive growth. Omit if no breakouts."
        ),
    )


def _build_user_prompt(signals: TrendSignals, original_product: str) -> str:
    return (
        f"Original product searched: {original_product!r}\n\n"
        f"{signals.summary()}\n\n"
        "Based on this Google Trends data, provide your strategic analysis."
    )


def generate_strategy(
    signals: TrendSignals,
    original_product: str,
    *,
    model: str | None = None,
    client: OpenAI | None = None,
) -> StrategyReport:
    """Generate a structured strategy report for the given trend signals.

    Args:
        signals:          Output of detect_signals() for one search term + geo.
        original_product: The raw product name the user originally typed.
        model:            OpenAI model to use; falls back to settings default.
        client:           Optional pre-built OpenAI client; creates one if None.

    Returns:
        StrategyReport with headline, insights, actions, and optional breakout note.
    """
    from config.settings import settings  # imported here to avoid circular load at module level

    resolved_model = model or settings.active_model
    instructor_client = settings.build_instructor_client() if client is None else instructor.from_openai(client)

    return instructor_client.chat.completions.create(
        model=resolved_model,
        response_model=StrategyReport,
        messages=[
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": _build_user_prompt(signals, original_product)},
        ],
    )
