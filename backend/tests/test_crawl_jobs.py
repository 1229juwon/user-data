"""Crawl/both/fallback job tests. All crawl worker output here is a synthetic fixture."""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx

from app.collectors.youtube_api import YouTubeApiClient
from app.schemas import CreateJobRequest, JobEventType, SourceType
from app.services.jobs import JobManager
from app.storage import get_job, list_items


class FixtureCrawl:
    """fixture: replays prepared worker messages instead of launching a browser."""

    def __init__(self, messages: list[dict[str, Any]]) -> None:
        self._messages = messages

    async def messages(self) -> AsyncIterator[dict[str, Any]]:
        for message in self._messages:
            yield message


def fixture_crawl_item(video_id: str, capture: str | None = None) -> dict[str, Any]:
    return {
        "type": "item",
        "video_id": video_id,
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "capture_file": capture,
        "fields": {
            "title": "fixture crawl title",
            "description": None,
            "channel_id": "fixture-channel",
            "channel_title": "fixture channel",
            "published_at": "2025-05-07T02:33:01-07:00",
            "view_count": 340,
            "like_count": 4,
            "comment_count": None,
            "thumbnail_url": None,
            "platform_ad_label": None,
            "platform_ad_label_source": None,
        },
        "raw": {"source": "fixture"},
    }


async def collect_events(manager: JobManager, job_id) -> list[Any]:
    events = []
    cursor = 0
    while True:
        next_event = await manager.events.next_event(job_id, cursor)
        if next_event is None:
            return events
        cursor, event = next_event
        events.append(event)


crawl_calls: list[Any] = []


def make_manager(
    tmp_path: Path,
    crawl_messages: list[dict[str, Any]],
    api_handler=None,
) -> JobManager:
    crawl_calls.clear()
    return JobManager(
        db_path=tmp_path / "data" / "app.db",
        project_root=tmp_path,
        api_key_provider=lambda: "fixture-secret",
        client_factory=lambda key, callback: YouTubeApiClient(
            key,
            on_quota_used=callback,
            transport=httpx.MockTransport(api_handler or (lambda request: httpx.Response(500))),
        ),
        crawl_factory=lambda query, max_items, captures_dir, prefix, video_ids: (
            crawl_calls.append(video_ids) or FixtureCrawl(crawl_messages)
        ),
    )


def test_crawl_job_stores_items_with_capture_and_nulls(tmp_path) -> None:
    async def run() -> None:
        manager = make_manager(
            tmp_path,
            [
                {"type": "page", "kind": "search", "pages_used": 1},
                fixture_crawl_item("fixture-a", "abc-fixture-a.png"),
                {
                    "type": "item_error",
                    "video_id": "fixture-b",
                    "url": "https://www.youtube.com/watch?v=fixture-b",
                    "error": "fixture timeout",
                    "raw": None,
                },
                {"type": "done", "pages_used": 3},
            ],
        )
        job = await manager.submit(
            CreateJobRequest(query="fixture", max_items=2, methods="crawl")
        )
        await manager.wait_for_job(job.id)
        stored = get_job(job.id, manager.db_path)
        items = list_items(job.id, manager.db_path)
        assert stored is not None and stored.status.value == "done"
        assert stored.api_quota_used == 0
        assert {item.method.value for item in items} == {"crawl"}
        ok_item = next(item for item in items if item.status.value == "ok")
        assert ok_item.capture_path == "data/captures/abc-fixture-a.png"
        assert ok_item.comment_count is None
        assert ok_item.platform_ad_label is None
        error_item = next(item for item in items if item.status.value == "error")
        assert error_item.error_message == "fixture timeout"
        await manager.shutdown()

    asyncio.run(run())


def test_crawl_fatal_fails_job_without_retry(tmp_path) -> None:
    async def run() -> None:
        manager = make_manager(
            tmp_path,
            [
                {"type": "page", "kind": "search", "pages_used": 1},
                {"type": "fatal", "error": "fixture CAPTCHA"},
            ],
        )
        job = await manager.submit(
            CreateJobRequest(query="fixture", max_items=2, methods="crawl")
        )
        await manager.wait_for_job(job.id)
        stored = get_job(job.id, manager.db_path)
        assert stored is not None and stored.status.value == "failed"
        assert "fixture CAPTCHA" in (stored.error_summary or "")
        events = await collect_events(manager, job.id)
        assert events[-1].event is JobEventType.JOB_FAILED
        await manager.shutdown()

    asyncio.run(run())


def test_api_quota_exhaustion_switches_to_crawl(tmp_path) -> None:
    def api_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            json={"error": {"errors": [{"reason": "quotaExceeded"}]}},
        )

    async def run() -> None:
        manager = make_manager(
            tmp_path,
            [fixture_crawl_item("fixture-a"), {"type": "done", "pages_used": 2}],
            api_handler,
        )
        job = await manager.submit(
            CreateJobRequest(query="fixture", max_items=1, methods="api")
        )
        await manager.wait_for_job(job.id)
        stored = get_job(job.id, manager.db_path)
        items = list_items(job.id, manager.db_path)
        events = await collect_events(manager, job.id)
        assert stored is not None and stored.status.value == "done"
        assert "quotaExceeded" in (stored.error_summary or "")
        assert [item.method.value for item in items] == ["crawl"]
        switched = [e for e in events if e.event is JobEventType.METHOD_SWITCHED]
        assert switched and switched[0].data["to"] == "crawl"
        await manager.shutdown()

    asyncio.run(run())


def test_both_mode_keeps_separate_records_per_method(tmp_path) -> None:
    def api_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/search"):
            return httpx.Response(200, json={"items": [{"id": {"videoId": "fixture-a"}}]})
        return httpx.Response(
            200,
            json={"items": [{"id": "fixture-a", "snippet": {"title": "fixture api title"}}]},
        )

    async def run() -> None:
        manager = make_manager(
            tmp_path,
            [fixture_crawl_item("fixture-a"), {"type": "done", "pages_used": 2}],
            api_handler,
        )
        job = await manager.submit(
            CreateJobRequest(query="fixture", max_items=1, methods="both")
        )
        await manager.wait_for_job(job.id)
        items = list_items(job.id, manager.db_path)
        assert sorted(item.method.value for item in items) == ["api", "crawl"]
        titles = {item.method.value: item.title for item in items}
        assert titles == {"api": "fixture api title", "crawl": "fixture crawl title"}
        # both mode crawls the same video_ids the API path found
        assert crawl_calls == [["fixture-a"]]
        events = await collect_events(manager, job.id)
        progress = [e.data for e in events if e.event is JobEventType.PROGRESS]
        assert progress[-1]["target"] == 2 and progress[-1]["collected"] == 2
        await manager.shutdown()

    asyncio.run(run())


def test_prefetched_job_labels_items_and_stays_prefetched(tmp_path) -> None:
    async def run() -> None:
        manager = make_manager(
            tmp_path,
            [fixture_crawl_item("fixture-a"), {"type": "done", "pages_used": 2}],
        )
        job = await manager.submit(
            CreateJobRequest(query="fixture", max_items=1, methods="crawl"),
            source_type=SourceType.PREFETCHED,
        )
        await manager.wait_for_job(job.id)
        stored = get_job(job.id, manager.db_path)
        items = list_items(job.id, manager.db_path)
        assert stored is not None and stored.source_type is SourceType.PREFETCHED
        assert all(item.source_type is SourceType.PREFETCHED for item in items)
        await manager.shutdown()

    asyncio.run(run())


def test_second_manager_cannot_run_while_first_holds_lock(tmp_path) -> None:
    """fixture: two managers sharing one project root model server + prefetch script."""
    from app.services.jobs import JobConflictError

    class SlowCrawl:
        def __init__(self) -> None:
            self.release = asyncio.Event()

        async def messages(self):
            await self.release.wait()
            yield {"type": "done", "pages_used": 1}

    async def run() -> None:
        slow = SlowCrawl()
        first = JobManager(
            db_path=tmp_path / "data" / "app.db",
            project_root=tmp_path,
            crawl_factory=lambda *args: slow,
        )
        second = make_manager(tmp_path, [{"type": "done", "pages_used": 1}])
        job = await first.submit(CreateJobRequest(query="fixture", max_items=1, methods="crawl"))
        rejected = False
        try:
            await second.submit(CreateJobRequest(query="fixture", max_items=1, methods="crawl"))
        except JobConflictError:
            rejected = True
        assert rejected
        slow.release.set()
        await first.wait_for_job(job.id)
        again = await second.submit(CreateJobRequest(query="fixture", max_items=1, methods="crawl"))
        await second.wait_for_job(again.id)
        await first.shutdown()
        await second.shutdown()

    asyncio.run(run())


def test_both_mode_crawl_failure_is_published_immediately(tmp_path) -> None:
    def api_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/search"):
            return httpx.Response(200, json={"items": [{"id": {"videoId": "fixture-a"}}]})
        return httpx.Response(200, json={"items": [{"id": "fixture-a"}]})

    async def run() -> None:
        manager = make_manager(tmp_path, [{"type": "fatal", "error": "fixture block"}], api_handler)
        job = await manager.submit(CreateJobRequest(query="fixture", max_items=1, methods="both"))
        await manager.wait_for_job(job.id)
        events = await collect_events(manager, job.id)
        kinds = [event.event for event in events]
        switched = kinds.index(JobEventType.METHOD_SWITCHED)
        assert switched < kinds.index(JobEventType.JOB_FINISHED)
        assert events[switched].data["failed_path"] == "crawl"
        stored = get_job(job.id, manager.db_path)
        assert stored is not None and stored.status.value == "done"
        assert "fixture block" in (stored.error_summary or "")
        await manager.shutdown()

    asyncio.run(run())


def test_worker_command_accepts_values_starting_with_dash(tmp_path) -> None:
    """Regression: YouTube video IDs (and queries) may start with '-'."""
    import importlib.util

    from app.services.crawl import WORKER_PATH, CrawlProcess

    spec = importlib.util.spec_from_file_location("crawl_worker_fixture", WORKER_PATH)
    assert spec is not None and spec.loader is not None
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)

    process = CrawlProcess(
        query="-fixture query",
        max_items=2,
        captures_dir=tmp_path,
        capture_prefix="fixture",
        video_ids=["-abcDEF1234", "xyz"],
    )
    args = worker.build_parser().parse_args(process._command[2:])
    assert args.query == "-fixture query"
    assert args.video_ids == "-abcDEF1234,xyz"
    assert args.max_items == 2
