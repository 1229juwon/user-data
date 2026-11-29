import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

import httpx

from app.schemas import ItemMethod, ItemRecord, ItemStatus, SourceType, utc_now


API_BASE_URL = "https://www.googleapis.com/youtube/v3/"
MAX_RESULTS_PER_REQUEST = 50
QUOTA_UNITS_PER_REQUEST = 1
VIDEO_PARTS = "snippet,statistics,paidProductPlacementDetails"
QuotaCallback = Callable[[str, int, bool], Awaitable[None]]
# (이전 키 라벨, 새 키 라벨, 전환 사유) — 키 값 자체는 넘기지 않는다.
KeySwitchCallback = Callable[[str, str, str], Awaitable[None]]

# API 쿼터 소진·한도 초과로 판단하는 YouTube API 오류 reason 값.
QUOTA_ERROR_REASONS = {"quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded"}
KEY_LABELS = ("main", "sub")


def _key_label(index: int) -> str:
    return KEY_LABELS[index] if index < len(KEY_LABELS) else f"key{index + 1}"


class YouTubeApiError(Exception):
    def __init__(self, message: str, *, reason: str | None = None) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class CollectedItem:
    item: ItemRecord
    raw_json: Mapping[str, Any]


class YouTubeApiClient:
    def __init__(
        self,
        api_key: str | Sequence[str],
        *,
        on_quota_used: QuotaCallback,
        on_key_switched: KeySwitchCallback | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        keys = [api_key] if isinstance(api_key, str) else list(api_key)
        if not keys:
            raise ValueError("At least one YouTube API key is required.")
        self._api_keys = keys
        self._key_index = 0
        self._on_quota_used = on_quota_used
        self.on_key_switched = on_key_switched
        self._client = httpx.Client(
            base_url=API_BASE_URL,
            timeout=httpx.Timeout(20.0, connect=10.0),
            transport=transport,
        )

    async def close(self) -> None:
        self._client.close()

    async def search_page(
        self, query: str, *, page_token: str | None = None
    ) -> Mapping[str, Any]:
        params: dict[str, str | int] = {
            "part": "snippet",
            "type": "video",
            "q": query,
            "maxResults": MAX_RESULTS_PER_REQUEST,
        }
        if page_token is not None:
            params["pageToken"] = page_token
        return await self._get("search", params)

    async def video_details(self, video_ids: list[str]) -> Mapping[str, Any]:
        if not video_ids or len(video_ids) > MAX_RESULTS_PER_REQUEST:
            raise ValueError("videos.list requires between 1 and 50 video IDs.")
        return await self._get(
            "videos",
            {"part": VIDEO_PARTS, "id": ",".join(video_ids)},
        )

    @property
    def active_key_label(self) -> str:
        return _key_label(self._key_index)

    async def _get(
        self, endpoint: str, params: Mapping[str, str | int]
    ) -> Mapping[str, Any]:
        # 한도 초과 응답이면 다음 키(보조 키)로 같은 요청을 다시 보낸다.
        while True:
            try:
                return await self._get_once(endpoint, params)
            except YouTubeApiError as error:
                if (
                    error.reason not in QUOTA_ERROR_REASONS
                    or self._key_index + 1 >= len(self._api_keys)
                ):
                    raise
                previous = self.active_key_label
                self._key_index += 1
                if self.on_key_switched is not None:
                    await self.on_key_switched(previous, self.active_key_label, str(error))

    async def _get_once(
        self, endpoint: str, params: Mapping[str, str | int]
    ) -> Mapping[str, Any]:
        try:
            response = await asyncio.to_thread(
                self._client.get,
                endpoint,
                params=params,
                headers={"X-Goog-Api-Key": self._api_keys[self._key_index]},
            )
        except httpx.TimeoutException:
            await self._on_quota_used(
                f"{endpoint}.list",
                QUOTA_UNITS_PER_REQUEST,
                False,
            )
            raise YouTubeApiError("YouTube API request timed out.") from None
        except httpx.RequestError:
            await self._on_quota_used(
                f"{endpoint}.list",
                QUOTA_UNITS_PER_REQUEST,
                False,
            )
            raise YouTubeApiError("YouTube API request failed due to a network error.") from None

        await self._on_quota_used(
            f"{endpoint}.list",
            QUOTA_UNITS_PER_REQUEST,
            True,
        )
        try:
            payload = response.json()
        except ValueError:
            raise YouTubeApiError(
                f"YouTube API returned an invalid response (HTTP {response.status_code})."
            ) from None
        if not isinstance(payload, dict):
            raise YouTubeApiError(
                f"YouTube API returned an invalid response (HTTP {response.status_code})."
            )
        if response.is_error:
            error = payload.get("error")
            errors = error.get("errors", []) if isinstance(error, dict) else []
            reason = None
            if errors and isinstance(errors[0], dict):
                reason_value = errors[0].get("reason")
                if isinstance(reason_value, str):
                    reason = reason_value
            suffix = f" ({reason})" if reason else ""
            raise YouTubeApiError(
                f"YouTube API returned HTTP {response.status_code}{suffix}.",
                reason=reason,
            )
        return payload


class YouTubeApiCollector:
    def __init__(
        self,
        client: YouTubeApiClient,
        *,
        source_type: SourceType = SourceType.LIVE,
    ) -> None:
        self._client = client
        self._source_type = source_type

    async def collect(
        self, *, query: str, job_id: UUID, max_items: int
    ) -> AsyncIterator[CollectedItem]:
        seen_video_ids: set[str] = set()
        seen_page_tokens: set[str] = set()
        candidates: list[tuple[str, Mapping[str, Any]]] = []
        page_token: str | None = None

        while len(seen_video_ids) < max_items:
            page = await self._client.search_page(query, page_token=page_token)
            search_items = page.get("items")
            if not isinstance(search_items, list):
                raise YouTubeApiError("YouTube API search response is missing items.")

            for result in search_items:
                if not isinstance(result, dict):
                    raise YouTubeApiError(
                        "YouTube API search response contains an invalid result."
                    )
                resource_id = result.get("id")
                video_id = resource_id.get("videoId") if isinstance(resource_id, dict) else None
                if not isinstance(video_id, str) or not video_id:
                    raise YouTubeApiError(
                        "YouTube API search result is missing a video ID."
                    )
                if video_id in seen_video_ids:
                    continue
                seen_video_ids.add(video_id)
                candidates.append((video_id, result))
                if len(seen_video_ids) >= max_items:
                    break

            next_page_token = page.get("nextPageToken")
            if (
                len(candidates) >= MAX_RESULTS_PER_REQUEST
                or len(seen_video_ids) >= max_items
                or not isinstance(next_page_token, str)
                or not next_page_token
            ):
                if candidates:
                    async for item in self._collect_batch(candidates, job_id):
                        yield item
                    candidates = []

            if len(seen_video_ids) >= max_items:
                break
            if not isinstance(next_page_token, str) or not next_page_token:
                break
            if next_page_token in seen_page_tokens:
                raise YouTubeApiError("YouTube API repeated a search page token.")
            seen_page_tokens.add(next_page_token)
            page_token = next_page_token

    async def _collect_batch(
        self,
        candidates: list[tuple[str, Mapping[str, Any]]],
        job_id: UUID,
    ) -> AsyncIterator[CollectedItem]:
        details_payload: Mapping[str, Any] | None = None
        failure: YouTubeApiError | None = None
        try:
            details_payload = await self._client.video_details(
                [video_id for video_id, _ in candidates]
            )
        except YouTubeApiError as error:
            failure = error

        response_items = details_payload.get("items") if details_payload is not None else []
        if failure is None and not isinstance(response_items, list):
            failure = YouTubeApiError(
                "YouTube API video details response is missing items."
            )
        details_by_id = {
            resource.get("id"): resource
            for resource in response_items
            if isinstance(resource, dict) and isinstance(resource.get("id"), str)
        } if isinstance(response_items, list) else {}

        for video_id, search_result in candidates:
            video = details_by_id.get(video_id)
            if failure is not None:
                item, raw_json = self._failed_item(
                    video_id,
                    search_result,
                    job_id,
                    str(failure),
                )
            elif video is None:
                item, raw_json = self._failed_item(
                    video_id,
                    search_result,
                    job_id,
                    "YouTube API returned no video details for this search result.",
                )
            else:
                item, raw_json = self._successful_item(video, job_id)
            yield CollectedItem(item=item, raw_json=raw_json)

        if failure is not None:
            raise failure

    def _failed_item(
        self,
        video_id: str,
        search_result: Mapping[str, Any],
        job_id: UUID,
        error_message: str,
    ) -> tuple[ItemRecord, Mapping[str, Any]]:
        return (
            ItemRecord(
                job_id=job_id,
                video_id=video_id,
                method=ItemMethod.API,
                source_type=self._source_type,
                collected_at=utc_now(),
                url=f"https://www.youtube.com/watch?v={video_id}",
                status=ItemStatus.ERROR,
                error_message=error_message,
            ),
            search_result,
        )

    def _successful_item(
        self, video: Mapping[str, Any], job_id: UUID
    ) -> tuple[ItemRecord, Mapping[str, Any]]:
        video_id = video.get("id")
        if not isinstance(video_id, str) or not video_id:
            raise YouTubeApiError("YouTube API video details are missing an ID.")
        snippet = video.get("snippet")
        snippet = snippet if isinstance(snippet, dict) else {}
        statistics = video.get("statistics")
        statistics = statistics if isinstance(statistics, dict) else {}
        thumbnails = snippet.get("thumbnails")
        thumbnails = thumbnails if isinstance(thumbnails, dict) else {}
        thumbnail = thumbnails.get("high") or thumbnails.get("medium") or thumbnails.get("default")
        thumbnail_url = thumbnail.get("url") if isinstance(thumbnail, dict) else None
        placement = video.get("paidProductPlacementDetails")
        placement_value = (
            placement.get("hasPaidProductPlacement")
            if isinstance(placement, dict)
            else None
        )
        ad_label = placement_value if isinstance(placement_value, bool) else None

        item = ItemRecord(
            job_id=job_id,
            video_id=video_id,
            method=ItemMethod.API,
            source_type=self._source_type,
            collected_at=utc_now(),
            url=f"https://www.youtube.com/watch?v={video_id}",
            title=_string_or_none(snippet.get("title")),
            description=_string_or_none(snippet.get("description")),
            channel_id=_string_or_none(snippet.get("channelId")),
            channel_title=_string_or_none(snippet.get("channelTitle")),
            published_at=_parse_datetime(snippet.get("publishedAt")),
            view_count=_parse_count(statistics.get("viewCount")),
            like_count=_parse_count(statistics.get("likeCount")),
            comment_count=_parse_count(statistics.get("commentCount")),
            thumbnail_url=_string_or_none(thumbnail_url),
            platform_ad_label=ad_label,
            platform_ad_label_source=(
                "YouTube Data API v3 paidProductPlacementDetails.hasPaidProductPlacement"
                if ad_label is not None
                else None
            ),
            status=ItemStatus.OK,
        )
        return item, video


def _string_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _parse_count(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    if isinstance(value, str) and value.isdecimal():
        return int(value)
    return None


def _parse_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed
