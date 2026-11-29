"""Collector tests use synthetic API fixtures only."""

import asyncio
from uuid import uuid4

import httpx
import pytest

from app.collectors.youtube_api import (
    YouTubeApiClient,
    YouTubeApiCollector,
    YouTubeApiError,
)


def test_collect_maps_details_and_missing_details_without_inventing_values() -> None:
    async def run() -> None:
        requests: list[httpx.Request] = []
        quota: list[tuple[str, int, bool]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            if request.url.path.endswith("/search"):
                return httpx.Response(
                    200,
                    json={
                        "items": [
                            {"id": {"videoId": "video-a"}, "snippet": {"title": "raw"}},
                            {"id": {"videoId": "video-b"}, "snippet": {"title": "raw"}},
                        ]
                    },
                )
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "video-a",
                            "snippet": {
                                "title": "원본 제목",
                                "publishedAt": "2026-11-25T01:00:00Z",
                                "channelId": "channel-a",
                                "channelTitle": "채널",
                                "thumbnails": {"high": {"url": "https://example.test/a.jpg"}},
                            },
                            "statistics": {"viewCount": "123", "likeCount": "8"},
                            "paidProductPlacementDetails": {
                                "hasPaidProductPlacement": True
                            },
                        }
                    ]
                },
            )

        async def record_quota(method: str, units: int, confirmed: bool) -> None:
            quota.append((method, units, confirmed))

        client = YouTubeApiClient(
            "fixture-secret",
            on_quota_used=record_quota,
            transport=httpx.MockTransport(handler),
        )
        try:
            collector = YouTubeApiCollector(client)
            results = [
                result
                async for result in collector.collect(
                    query="fixture query",
                    job_id=uuid4(),
                    max_items=2,
                )
            ]
        finally:
            await client.close()

        assert [request.url.path.rsplit("/", 1)[-1] for request in requests] == [
            "search",
            "videos",
        ]
        assert [request.url.params["part"] for request in requests] == [
            "snippet",
            "snippet,statistics,paidProductPlacementDetails",
        ]
        assert all("key" not in request.url.params for request in requests)
        assert all(
            request.headers["x-goog-api-key"] == "fixture-secret"
            for request in requests
        )
        assert quota == [
            ("search.list", 1, True),
            ("videos.list", 1, True),
        ]
        successful, missing = results
        assert successful.item.status.value == "ok"
        assert successful.item.title == "원본 제목"
        assert successful.item.view_count == 123
        assert successful.item.like_count == 8
        assert successful.item.comment_count is None
        assert successful.item.platform_ad_label is True
        assert successful.raw_json["id"] == "video-a"
        assert missing.item.status.value == "error"
        assert missing.item.error_message
        assert missing.item.platform_ad_label is None
        assert missing.raw_json["id"]["videoId"] == "video-b"

    asyncio.run(run())


def test_api_error_does_not_expose_api_key() -> None:
    async def run() -> None:
        quota: list[tuple[str, int, bool]] = []
        requests: list[httpx.Request] = []

        async def record_quota(method: str, units: int, confirmed: bool) -> None:
            quota.append((method, units, confirmed))

        client = YouTubeApiClient(
            "fixture-secret",
            on_quota_used=record_quota,
            transport=httpx.MockTransport(
                lambda request: requests.append(request)
                or httpx.Response(
                    403,
                    json={
                        "error": {
                            "errors": [{"reason": "quotaExceeded"}],
                            "message": "Quota exceeded",
                        }
                    },
                )
            ),
        )
        try:
            with pytest.raises(YouTubeApiError) as caught:
                await client.search_page("fixture query")
        finally:
            await client.close()

        assert str(caught.value) == "YouTube API returned HTTP 403 (quotaExceeded)."
        assert "fixture-secret" not in str(caught.value)
        assert "key" not in requests[0].url.params
        assert requests[0].headers["x-goog-api-key"] == "fixture-secret"
        assert quota == [("search.list", 1, True)]

    asyncio.run(run())


def test_unconfirmed_network_failure_is_not_counted_as_used_quota() -> None:
    async def run() -> None:
        quota: list[tuple[str, int, bool]] = []

        async def record_quota(method: str, units: int, confirmed: bool) -> None:
            quota.append((method, units, confirmed))

        def fail_request(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("fixture network failure", request=request)

        client = YouTubeApiClient(
            "fixture-secret",
            on_quota_used=record_quota,
            transport=httpx.MockTransport(fail_request),
        )
        try:
            with pytest.raises(YouTubeApiError, match="network error"):
                await client.search_page("fixture query")
        finally:
            await client.close()

        assert quota == [("search.list", 1, False)]

    asyncio.run(run())


def test_video_mapping_keeps_unprovided_values_null() -> None:
    job_id = uuid4()
    collector = YouTubeApiCollector(None)  # type: ignore[arg-type]
    item, raw_json = collector._successful_item(
        {
            "id": "fixture-video",
            "snippet": {"title": "fixture title"},
            "statistics": {"viewCount": "42"},
        },
        job_id,
    )

    assert item.job_id == job_id
    assert item.title == "fixture title"
    assert item.view_count == 42
    assert item.like_count is None
    assert item.comment_count is None
    assert item.published_at is None
    assert item.platform_ad_label is None
    assert item.platform_ad_label_source is None
    assert raw_json["id"] == "fixture-video"


def test_collect_fetches_details_when_limit_reached_before_last_page() -> None:
    """fixture: search page with nextPageToken and more results than max_items."""

    async def run() -> None:
        paths: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            paths.append(request.url.path)
            if request.url.path.endswith("/search"):
                return httpx.Response(
                    200,
                    json={
                        "nextPageToken": "fixture-next",
                        "items": [
                            {"id": {"videoId": f"fixture-{index}"}}
                            for index in range(10)
                        ],
                    },
                )
            ids = request.url.params["id"].split(",")
            return httpx.Response(
                200, json={"items": [{"id": video_id} for video_id in ids]}
            )

        async def record_quota(method: str, units: int, confirmed: bool) -> None:
            return None

        client = YouTubeApiClient(
            "fixture-secret",
            on_quota_used=record_quota,
            transport=httpx.MockTransport(handler),
        )
        try:
            collector = YouTubeApiCollector(client)
            results = [
                result
                async for result in collector.collect(
                    query="fixture", job_id=uuid4(), max_items=3
                )
            ]
        finally:
            await client.close()

        assert [result.item.video_id for result in results] == [
            "fixture-0",
            "fixture-1",
            "fixture-2",
        ]
        assert all(result.item.status.value == "ok" for result in results)
        assert sum(path.endswith("/search") for path in paths) == 1
        assert sum(path.endswith("/videos") for path in paths) == 1

    asyncio.run(run())


def test_quota_error_retries_same_request_with_sub_key() -> None:
    """fixture: main key returns quotaExceeded, sub key succeeds."""

    async def run() -> None:
        used_keys: list[str] = []
        switches: list[tuple[str, str, str]] = []
        quota: list[tuple[str, int, bool]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            key = request.headers["x-goog-api-key"]
            used_keys.append(key)
            if key == "fixture-main":
                return httpx.Response(
                    403, json={"error": {"errors": [{"reason": "quotaExceeded"}]}}
                )
            return httpx.Response(200, json={"items": []})

        async def record_quota(method: str, units: int, confirmed: bool) -> None:
            quota.append((method, units, confirmed))

        async def record_switch(previous: str, current: str, reason: str) -> None:
            switches.append((previous, current, reason))

        client = YouTubeApiClient(
            ["fixture-main", "fixture-sub"],
            on_quota_used=record_quota,
            on_key_switched=record_switch,
            transport=httpx.MockTransport(handler),
        )
        try:
            assert await client.search_page("q") == {"items": []}
            assert await client.search_page("q") == {"items": []}
        finally:
            await client.close()

        assert used_keys == ["fixture-main", "fixture-sub", "fixture-sub"]
        assert switches == [
            ("main", "sub", "YouTube API returned HTTP 403 (quotaExceeded).")
        ]
        assert all("fixture" not in reason for _, _, reason in switches)
        assert len(quota) == 3

    asyncio.run(run())


def test_quota_error_on_all_keys_raises() -> None:
    async def run() -> None:
        async def ignore(*_: object) -> None:
            return None

        client = YouTubeApiClient(
            ["fixture-main", "fixture-sub"],
            on_quota_used=ignore,
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    403, json={"error": {"errors": [{"reason": "quotaExceeded"}]}}
                )
            ),
        )
        try:
            with pytest.raises(YouTubeApiError) as caught:
                await client.search_page("q")
        finally:
            await client.close()
        assert caught.value.reason == "quotaExceeded"
        assert client.active_key_label == "sub"

    asyncio.run(run())


def test_non_quota_error_does_not_switch_key() -> None:
    async def run() -> None:
        used_keys: list[str] = []

        async def ignore(*_: object) -> None:
            return None

        def handler(request: httpx.Request) -> httpx.Response:
            used_keys.append(request.headers["x-goog-api-key"])
            return httpx.Response(
                400, json={"error": {"errors": [{"reason": "badRequest"}]}}
            )

        client = YouTubeApiClient(
            ["fixture-main", "fixture-sub"],
            on_quota_used=ignore,
            transport=httpx.MockTransport(handler),
        )
        try:
            with pytest.raises(YouTubeApiError):
                await client.search_page("q")
        finally:
            await client.close()
        assert used_keys == ["fixture-main"]

    asyncio.run(run())
