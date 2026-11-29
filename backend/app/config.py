import os
from pathlib import Path

from dotenv import load_dotenv

from app.db import PROJECT_ROOT


load_dotenv(PROJECT_ROOT / ".env")


def youtube_api_key() -> str:
    value = os.getenv("YOUTUBE_API_KEY", "").strip()
    if not value:
        raise RuntimeError("YOUTUBE_API_KEY is not configured.")
    return value


def youtube_api_keys() -> list[str]:
    """기본 키(YOUTUBE_API_KEY) 다음에 보조 키(YOUTUBE_API_KEY_SUB)를 순서대로 반환한다."""
    keys = [youtube_api_key()]
    sub = os.getenv("YOUTUBE_API_KEY_SUB", "").strip()
    if sub and sub not in keys:
        keys.append(sub)
    return keys
