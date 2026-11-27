"""YouTube 페이지 수집 워커 (별도 프로세스).

FastAPI 프로세스와 분리해 실행하며, 결과를 표준 출력에 JSON Lines로 내보낸다.

운영 규칙 (CLAUDE.md 6장):
- 로그인, 쿠키 주입, CAPTCHA 우회, 프록시, 지문 위장을 하지 않는다.
- 브라우저 1개, 페이지 1개만 순차적으로 사용한다.
- 페이지 이동 사이에 고정 간격(최소 3초)을 둔다.
- 작업당 페이지 수 상한(기본 20, 검색 결과 페이지 포함)을 지킨다.
- 차단·CAPTCHA·구조 변경을 감지하면 재시도 없이 즉시 중단하고 fatal 메시지를 낸다.
- 파싱하지 못한 값은 null로 둔다.

출력 메시지 형식 (한 줄에 JSON 하나):
  {"type": "page", "kind": "search"|"watch", "url": ..., "pages_used": n, "page_limit": n}
  {"type": "search_results", "count": n, "planned": n}
  {"type": "item", "video_id": ..., "url": ..., "fields": {...}, "raw": {...}, "capture_file": ...}
  {"type": "item_error", "video_id": ..., "url": ..., "error": ..., "raw": {...}|null}
  {"type": "fatal", "error": ...}
  {"type": "done", "pages_used": n, "page_limit_reached": bool}
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse
from uuid import uuid4

MIN_INTERVAL_SEC = 3.0
DEFAULT_PAGE_LIMIT = 20
NAVIGATION_TIMEOUT_MS = 30_000
# 검색 결과 필터: 동영상만 (YouTube 검색 화면의 "동영상" 필터와 동일한 값)
VIDEO_FILTER = "EgIQAQ%253D%253D"


class BlockedError(Exception):
    """차단, CAPTCHA, 동의 화면, 구조 변경 등으로 수집을 계속할 수 없는 상태."""


def emit(message: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def text_of(value: Any) -> str | None:
    if not isinstance(value, dict):
        return None
    simple = value.get("simpleText")
    if isinstance(simple, str):
        return simple
    runs = value.get("runs")
    if isinstance(runs, list):
        parts = [run.get("text") for run in runs if isinstance(run, dict)]
        if parts and all(isinstance(part, str) for part in parts):
            return "".join(parts)
    return None


def digits_or_none(value: Any) -> int | None:
    if isinstance(value, str) and value.isdecimal():
        return int(value)
    return None


def iso_with_tz_or_none(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.isoformat()


def find_video_renderers(node: Any, found: list[dict[str, Any]]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "videoRenderer" and isinstance(value, dict):
                found.append(value)
            else:
                find_video_renderers(value, found)
    elif isinstance(node, list):
        for value in node:
            find_video_renderers(value, found)


def check_not_blocked(page: Any) -> None:
    parsed = urlparse(page.url)
    host = parsed.hostname or ""
    if host.startswith("consent.") or "/sorry" in parsed.path:
        raise BlockedError(f"YouTube가 동의/차단 화면으로 이동시켰습니다 ({host}{parsed.path}).")
    if host not in {"www.youtube.com", "youtube.com", "m.youtube.com"}:
        raise BlockedError(f"예상하지 않은 페이지로 이동했습니다 ({host}).")
    has_captcha = page.evaluate(
        "() => !!document.querySelector('form#captcha-form, iframe[src*=\"recaptcha\"]')"
    )
    if has_captcha:
        raise BlockedError("CAPTCHA 화면이 표시되어 수집을 중단했습니다.")


def read_global_json(page: Any, name: str) -> Any:
    payload = page.evaluate(f"() => window.{name} ? JSON.stringify(window.{name}) : null")
    return json.loads(payload) if isinstance(payload, str) else None


def parse_watch(player: dict[str, Any]) -> dict[str, Any]:
    details = player.get("videoDetails")
    details = details if isinstance(details, dict) else {}
    microformat = player.get("microformat")
    microformat = microformat if isinstance(microformat, dict) else {}
    micro = microformat.get("playerMicroformatRenderer")
    micro = micro if isinstance(micro, dict) else {}

    thumbnails = details.get("thumbnail", {}).get("thumbnails") if isinstance(details.get("thumbnail"), dict) else None
    thumbnail_url = None
    if isinstance(thumbnails, list) and thumbnails and isinstance(thumbnails[-1], dict):
        url = thumbnails[-1].get("url")
        thumbnail_url = url if isinstance(url, str) else None

    overlay = player.get("paidContentOverlay")
    overlay_renderer = overlay.get("paidContentOverlayRenderer") if isinstance(overlay, dict) else None
    # 오버레이가 있을 때만 true. 없다고 해서 false로 확정할 근거는 없으므로 null.
    ad_label = True if isinstance(overlay_renderer, dict) else None
    overlay_text = text_of(overlay_renderer.get("text")) if isinstance(overlay_renderer, dict) else None

    def str_or_none(value: Any) -> str | None:
        return value if isinstance(value, str) else None

    return {
        "title": str_or_none(details.get("title")),
        "description": str_or_none(details.get("shortDescription")),
        "channel_id": str_or_none(details.get("channelId")),
        "channel_title": str_or_none(details.get("author")),
        "published_at": iso_with_tz_or_none(micro.get("publishDate")),
        "view_count": digits_or_none(details.get("viewCount")),
        "like_count": digits_or_none(micro.get("likeCount")),
        "comment_count": None,
        "thumbnail_url": thumbnail_url,
        "platform_ad_label": ad_label,
        "platform_ad_label_source": (
            "YouTube 시청 페이지 ytInitialPlayerResponse.paidContentOverlay"
            + (f" (표시 문구: {overlay_text})" if overlay_text else "")
            if ad_label is not None
            else None
        ),
    }


def run(args: argparse.Namespace) -> int:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import TimeoutError as PlaywrightTimeout
    from playwright.sync_api import sync_playwright

    interval = max(MIN_INTERVAL_SEC, args.interval)
    page_limit = max(1, args.page_limit)
    captures_dir = Path(args.captures_dir)
    captures_dir.mkdir(parents=True, exist_ok=True)
    pages_used = 0
    last_navigation = 0.0

    def navigate(page: Any, url: str, kind: str) -> None:
        nonlocal pages_used, last_navigation
        # 이전 페이지 처리(로딩·캡처)가 끝난 뒤 매번 고정 간격만큼 쉰다.
        if last_navigation:
            time.sleep(interval)
        pages_used += 1
        last_navigation = time.monotonic()
        emit({"type": "page", "kind": kind, "url": url, "pages_used": pages_used, "page_limit": page_limit})
        page.goto(url, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT_MS)
        check_not_blocked(page)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            context = browser.new_context(locale="ko-KR", viewport={"width": 1280, "height": 900})
            page = context.new_page()

            if args.video_ids:
                # 병행 모드: API 경로가 찾은 영상과 같은 video_id의 시청 페이지를 수집한다.
                requested = [value for value in args.video_ids.split(",") if value]
                unique = [{"videoId": value} for value in dict.fromkeys(requested)]
                planned = unique[: max(0, min(args.max_items, page_limit))]
                emit({"type": "search_results", "count": len(unique), "planned": len(planned), "from": "video_ids"})
            else:
                search_url = (
                    "https://www.youtube.com/results?search_query="
                    + quote(args.query)
                    + f"&sp={VIDEO_FILTER}"
                )
                try:
                    navigate(page, search_url, "search")
                except BlockedError as error:
                    emit({"type": "fatal", "error": str(error)})
                    return 2
                except (PlaywrightTimeout, PlaywrightError) as error:
                    emit({"type": "fatal", "error": f"검색 결과 페이지를 열지 못했습니다: {error.__class__.__name__}"})
                    return 2

                initial_data = read_global_json(page, "ytInitialData")
                if not isinstance(initial_data, dict):
                    emit({"type": "fatal", "error": "검색 결과 페이지 구조를 확인할 수 없습니다 (ytInitialData 없음)."})
                    return 2
                renderers: list[dict[str, Any]] = []
                find_video_renderers(initial_data.get("contents"), renderers)
                unique: list[dict[str, Any]] = []
                seen: set[str] = set()
                for renderer in renderers:
                    video_id = renderer.get("videoId")
                    if isinstance(video_id, str) and video_id and video_id not in seen:
                        seen.add(video_id)
                        unique.append(renderer)

                planned = unique[: max(0, min(args.max_items, page_limit - pages_used))]
                emit({"type": "search_results", "count": len(unique), "planned": len(planned)})
                if not unique:
                    emit({"type": "fatal", "error": "검색 결과 페이지에서 영상 항목을 찾지 못했습니다 (구조 변경 가능성)."})
                    return 2

            for renderer in planned:
                video_id = renderer["videoId"]
                watch_url = f"https://www.youtube.com/watch?v={video_id}"
                search_snapshot = None if args.video_ids else {
                    "videoId": video_id,
                    "title": text_of(renderer.get("title")),
                    "ownerText": text_of(renderer.get("ownerText")),
                    "viewCountText": text_of(renderer.get("viewCountText")),
                    "publishedTimeText": text_of(renderer.get("publishedTimeText")),
                    "lengthText": text_of(renderer.get("lengthText")),
                }
                try:
                    navigate(page, watch_url, "watch")
                except BlockedError as error:
                    emit({"type": "fatal", "error": str(error)})
                    return 2
                except (PlaywrightTimeout, PlaywrightError) as error:
                    emit({
                        "type": "item_error",
                        "video_id": video_id,
                        "url": watch_url,
                        "error": f"시청 페이지를 열지 못했습니다: {error.__class__.__name__}",
                        "raw": {"source": "youtube_watch_page", "page_url": watch_url, "search_result": search_snapshot},
                    })
                    continue

                fetched_at = now_iso()
                player = read_global_json(page, "ytInitialPlayerResponse")
                if not isinstance(player, dict) or not isinstance(player.get("videoDetails"), dict):
                    emit({"type": "fatal", "error": "시청 페이지 구조를 확인할 수 없습니다 (ytInitialPlayerResponse 없음)."})
                    return 2

                try:
                    page.wait_for_selector("ytd-watch-metadata h1", timeout=8_000)
                except PlaywrightTimeout:
                    pass
                capture_name = f"{args.capture_prefix}-{video_id}-{uuid4().hex[:8]}.png"
                capture_file: str | None = None
                try:
                    page.screenshot(path=str(captures_dir / capture_name))
                    capture_file = capture_name
                except PlaywrightError:
                    capture_file = None

                fields = parse_watch(player)
                micro = player.get("microformat", {}).get("playerMicroformatRenderer") if isinstance(player.get("microformat"), dict) else None
                emit({
                    "type": "item",
                    "video_id": video_id,
                    "url": watch_url,
                    "fields": fields,
                    "capture_file": capture_file,
                    "raw": {
                        "source": "youtube_watch_page",
                        "page_url": watch_url,
                        "final_url": page.url,
                        "fetched_at": fetched_at,
                        "search_result": search_snapshot,
                        "videoDetails": player.get("videoDetails"),
                        "playerMicroformatRenderer": micro,
                        "paidContentOverlay": player.get("paidContentOverlay"),
                    },
                })

            emit({
                "type": "done",
                "pages_used": pages_used,
                "page_limit_reached": pages_used >= page_limit,
            })
            return 0
        finally:
            browser.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="YouTube 페이지 수집 워커")
    parser.add_argument("--query", required=True)
    parser.add_argument("--max-items", type=int, required=True)
    parser.add_argument("--page-limit", type=int, default=DEFAULT_PAGE_LIMIT)
    parser.add_argument("--interval", type=float, default=MIN_INTERVAL_SEC)
    parser.add_argument("--captures-dir", required=True)
    parser.add_argument("--capture-prefix", default="capture")
    parser.add_argument("--video-ids", default="", help="쉼표로 구분한 video_id. 주면 검색 없이 해당 시청 페이지만 수집")
    return parser


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = build_parser().parse_args()
    try:
        return run(args)
    except Exception as error:  # 워커 예외는 숨기지 않고 fatal로 보고
        emit({"type": "fatal", "error": f"크롤링 워커 오류: {error.__class__.__name__}: {error}"})
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
