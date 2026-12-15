from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


@dataclass(frozen=True)
class Settings:
    hindsight_api_key: str | None
    hindsight_base_url: str
    groq_api_key: str | None
    groq_model: str
    local_memory_dir: Path


def load_settings() -> Settings:
    local_dir = Path(_env("LOCAL_MEMORY_DIR") or str(ROOT / ".local_memory"))
    return Settings(
        hindsight_api_key=_env("HINDSIGHT_API_KEY") or None,
        hindsight_base_url=_env("HINDSIGHT_BASE_URL", "https://api.hindsight.ai"),
        groq_api_key=_env("GROQ_API_KEY") or None,
        groq_model=_env("GROQ_MODEL", "openai/gpt-oss-120b"),
        local_memory_dir=local_dir,
    )
