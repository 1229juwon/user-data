"""YouTube API 연결 확인 (preflight.ps1 -CheckApi). videos.list 1회 호출 = 쿼터 1단위."""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.collectors.youtube_api import YouTubeApiClient, YouTubeApiError  # noqa: E402
from app.config import youtube_api_key  # noqa: E402


async def main() -> None:
    async def ignore(*_: object) -> None:
        return None

    client = YouTubeApiClient(youtube_api_key(), on_quota_used=ignore)
    try:
        response = await client.video_details(["dQw4w9WgXcQ"])
        print("OK", len(response.get("items", [])))
    except YouTubeApiError as error:
        print("ERR", error)
    finally:
        await client.close()


asyncio.run(main())
