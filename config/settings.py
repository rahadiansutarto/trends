"""Central settings loader for Open Claw Agent.

All environment access goes through the `settings` singleton.
Never read os.environ directly elsewhere in the codebase.

Supported providers (set PROVIDER in .env):
  openai  — requires OPENAI_API_KEY
  ollama  — requires a running `ollama serve`; no API key needed
"""

from __future__ import annotations

import os
from typing import Literal

import instructor
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

Provider = Literal["openai", "ollama"]


class Settings:
    provider: Provider
    openai_api_key: str
    openai_model: str
    ollama_model: str
    ollama_base_url: str
    playwright_headless: bool

    def __init__(self) -> None:
        raw_provider = os.getenv("PROVIDER", "openai").lower()
        if raw_provider not in ("openai", "ollama"):
            raise RuntimeError(f"PROVIDER must be 'openai' or 'ollama', got: {raw_provider!r}")
        self.provider = raw_provider  # type: ignore[assignment]

        self.openai_api_key = os.getenv("OPENAI_API_KEY", "")
        self.openai_model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")

        self.ollama_model = os.getenv("OLLAMA_MODEL", "mistral")
        self.ollama_base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1")

        self.playwright_headless = os.getenv("PLAYWRIGHT_HEADLESS", "true").lower() != "false"

        if self.provider == "openai" and not self.openai_api_key:
            raise RuntimeError(
                "OPENAI_API_KEY is not set. "
                "Add your key to .env, or set PROVIDER=ollama to run without one."
            )

    @property
    def active_model(self) -> str:
        """The model name that will be used for LLM calls."""
        return self.ollama_model if self.provider == "ollama" else self.openai_model

    def build_openai_client(self) -> OpenAI:
        """Return a raw OpenAI-compatible client for the active provider."""
        if self.provider == "ollama":
            return OpenAI(base_url=self.ollama_base_url, api_key="ollama")
        return OpenAI(api_key=self.openai_api_key)

    def build_instructor_client(self) -> instructor.Instructor:
        """Return an instructor-wrapped client ready for structured output calls."""
        return instructor.from_openai(self.build_openai_client())


settings = Settings()
