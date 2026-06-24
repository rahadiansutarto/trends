"""Generalize raw product names into unbranded search phrases."""

from __future__ import annotations

import re
from collections.abc import Sequence

import instructor
from openai import OpenAI
from pydantic import BaseModel, ConfigDict, Field, field_validator

TRADE_SYMBOL_PATTERN = re.compile(r"[®™©℠]")
LOCAL_VOLUME_PATTERN = re.compile(
    r"""
    (?:
        \b\d+(?:[.,]\d+)?\s*
        (?:
            ml|m l|millilit(?:er|re)s?|
            l|lit(?:er|re)s?|
            fl\.?\s*oz|fluid\s*ounces?|
            oz|ounces?|
            g|grams?|
            kg|kilograms?|
            mg|milligrams?|
            lb|lbs|pounds?|
            count|ct|pcs?|pieces?|
            pack|packs?|pk
        )\b
    )
    """,
    flags=re.IGNORECASE | re.VERBOSE,
)
MULTIPACK_PATTERN = re.compile(r"(?i)\b\d+\s*(?:x|×)\s*\d+(?:[.,]\d+)?\s*[a-z]+\b")
WHITESPACE_PATTERN = re.compile(r"\s+")


class GeneralizedProduct(BaseModel):
    """Strict structured output for a single product."""

    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    source_product: str = Field(description="The original raw product string.")
    normalized_product: str = Field(description="The product string after regex cleanup.")
    search_phrases: list[str] = Field(
        min_length=3,
        max_length=3,
        description="Exactly three unbranded search phrases for this product.",
    )

    @field_validator("search_phrases")
    @classmethod
    def require_three_distinct_phrases(cls, phrases: list[str]) -> list[str]:
        normalized = [phrase.strip().lower() for phrase in phrases]
        if any(not phrase for phrase in normalized):
            raise ValueError("search phrases must not be blank")
        if len(set(normalized)) != 3:
            raise ValueError("search phrases must be distinct")
        return phrases


class GeneralizedProductBatch(BaseModel):
    """Strict structured output for a batch of products."""

    model_config = ConfigDict(extra="forbid", strict=True)

    products: list[GeneralizedProduct]


def clean_product_string(raw_product: str) -> str:
    """Remove local volume markers and trade symbols from a product string."""
    cleaned = TRADE_SYMBOL_PATTERN.sub("", raw_product)
    cleaned = MULTIPACK_PATTERN.sub("", cleaned)
    cleaned = LOCAL_VOLUME_PATTERN.sub("", cleaned)
    cleaned = WHITESPACE_PATTERN.sub(" ", cleaned)
    return cleaned.strip(" -_/,:;")


def build_generalization_prompt(products: Sequence[tuple[str, str]]) -> str:
    """Build a compact prompt for batch product generalization."""
    product_lines = "\n".join(
        f"{index}. source={source!r}; normalized={normalized!r}"
        for index, (source, normalized) in enumerate(products, start=1)
    )

    return (
        "For each product below, generate exactly three unbranded search phrases. "
        "Do not include brand names, retailer names, local volume markers, pack sizes, "
        "trade symbols, or marketing claims. Keep each phrase short and suitable for "
        "Google Trends comparison.\n\n"
        f"{product_lines}"
    )


def generalize_products(
    raw_products: Sequence[str],
    *,
    model: str | None = None,
    client: OpenAI | None = None,
) -> list[GeneralizedProduct]:
    """Batch-generalize raw product strings into exactly three search phrases each."""
    from config.settings import settings  # lazy import avoids circular load at module level

    resolved_model = model or settings.active_model
    resolved_client = client or settings.build_openai_client()

    prepared_products = [
        (raw_product, clean_product_string(raw_product))
        for raw_product in raw_products
        if raw_product.strip()
    ]

    if not prepared_products:
        return []

    instructor_client = instructor.from_openai(resolved_client)
    response = instructor_client.chat.completions.create(
        model=resolved_model,
        response_model=GeneralizedProductBatch,
        messages=[
            {
                "role": "system",
                "content": (
                    "You convert product names into generic, unbranded search phrases. "
                    "Return strict JSON matching the provided schema."
                ),
            },
            {
                "role": "user",
                "content": build_generalization_prompt(prepared_products),
            },
        ],
    )

    if len(response.products) != len(prepared_products):
        raise ValueError("model returned a different number of products than requested")

    return response.products
