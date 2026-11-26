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
