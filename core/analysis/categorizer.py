"""Auto-detect the best Google Trends category for a product using the LLM."""

from __future__ import annotations

import yaml
from pydantic import BaseModel, ConfigDict, Field

_SETTINGS_YAML = (
    __import__("pathlib").Path(__file__).parent.parent.parent / "config" / "settings.yaml"
)


def _load_categories() -> list[dict]:
    with _SETTINGS_YAML.open(encoding="utf-8") as f:
        return yaml.safe_load(f).get("categories", [])


class CategoryPick(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category_id: int = Field(description="The integer category ID from the provided list.")
    category_label: str = Field(description="The label matching the chosen category ID.")
    reasoning: str = Field(description="One sentence explaining why this category fits the product.")


def detect_category(product: str) -> tuple[int, str]:
    """Return (category_id, category_label) that best fits the product.

    Uses the LLM to pick from the categories defined in config/settings.yaml.
    Falls back to category 44 (Fashion & Beauty) if detection fails.
    """
    from config.settings import settings  # lazy import

    categories = _load_categories()
    if not categories:
        return 44, "Fashion & Beauty"

    category_lines = "\n".join(
        f"  - id={c['id']}, label={c['label']}" for c in categories
    )

    import instructor

    client = settings.build_instructor_client()
    try:
        pick: CategoryPick = client.chat.completions.create(
            model=settings.active_model,
            response_model=CategoryPick,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You classify products into Google Trends categories. "
                        "Pick exactly one category from the list provided."
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"Product: {product!r}\n\n"
                        f"Available categories:\n{category_lines}\n\n"
                        "Which category best fits this product?"
                    ),
                },
            ],
        )
        return pick.category_id, pick.category_label
    except Exception:
        # Safe fallback — don't crash the pipeline over categorization
        return 44, "Fashion & Beauty"
