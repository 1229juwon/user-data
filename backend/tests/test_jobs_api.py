"""Job API tests use synthetic YouTube responses only."""

import asyncio
import json

import httpx
from starlette.requests import Request

from app.collectors.youtube_api import YouTubeApiClient
from app.api.jobs import stream_job_events
from app.main import app
from app.schemas import CreateJobRequest
from app.services.jobs import JobManager
from app.storage import get_job, list_items


def test_job_api_persists_results_and_streams_progress(tmp_path) -> None:
    async def run() -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/search"):
                return httpx.Response(
                    200,
                    json={
                        "items": [
                            {
                                "id": {"videoId": "fixture-a"},
                                "snippet": {"title": "검색 원본"},
                            },
                            {
                                "id": {"videoId": "fixture-b"},
                                "snippet": {"title": "검색 원본"},
                            },
                        ]
                    },
                )
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "fixture-a",
                            "snippet": {
                                "title": "상세 원본",
                                "channelId": "channel-a",
                                "channelTitle": "채널",
                            },
                            "statistics": {"viewCount": "17"},
                        }
                    ]
                },
            )

        manager = JobManager(
            db_path=tmp_path / "data" / "app.db",
            project_root=tmp_path,
            api_key_provider=lambda: "fixture-secret",
            client_factory=lambda key, callback: YouTubeApiClient(
                key,
                on_quota_used=callback,
                transport=httpx.MockTransport(handler),
            ),
        )
        try:
            app.state.job_manager = manager
            created_job = await manager.submit(
                CreateJobRequest(
                    query="fixture query",
                    max_items=2,
                    methods="api",
                )
            )
            job_id = created_job.id
            await manager.wait_for_job(job_id)

            stored_job = get_job(job_id, manager.db_path)
            items = list_items(job_id, manager.db_path)
            event_data = []
            cursor = 0
            while True:
                next_event = await manager.events.next_event(job_id, cursor)
                if next_event is None:
                    break
                cursor, event = next_event
                event_data.append(
                    {"event": event.event.value, "data": event.data}
                )

            async def receive() -> dict[str, object]:
                return {"type": "http.request", "body": b"", "more_body": False}

            request = Request(
                {
                    "type": "http",
                    "asgi": {"version": "3.0"},
                    "http_version": "1.1",
                    "method": "GET",
                    "scheme": "http",
                    "path": f"/api/jobs/{job_id}/events",
                    "raw_path": f"/api/jobs/{job_id}/events".encode(),
                    "query_string": b"",
                    "headers": [],
                    "server": ("test", 80),
                    "client": ("test", 1234),
                    "app": app,
                },
                receive=receive,
            )
            stream_response = await stream_job_events(job_id, request)
            stream_chunks = [
                chunk if isinstance(chunk, bytes) else chunk.encode()
                async for chunk in stream_response.body_iterator
            ]
            stream_body = b"".join(stream_chunks).decode("utf-8")

            progress_events = [
                event["data"] for event in event_data if event["event"] == "progress"
            ]

            assert stored_job is not None
            assert stored_job.status.value == "done"
            assert stored_job.api_quota_used == 2
            assert stored_job.collected_at is not None
            assert len(items) == 2
            assert {item.status.value for item in items} == {"ok", "error"}
            assert {item.source_type.value for item in items} == {"live"}
            assert all(item.raw_path for item in items)
            assert event_data[-1]["event"] == "job_finished"
            assert "event: job_finished" in stream_body
            assert "data: " in stream_body
            assert any(
                event["event"] == "quota_update"
                and event["data"]["api_quota_used"] == 2
                and event["data"]["confirmed"] is True
                for event in event_data
            )
            assert progress_events
            assert all(
                event["collected"] == event["ok"] + event["error"]
                for event in progress_events
            )
            assert "fixture-secret" not in json.dumps(event_data)
        finally:
            await manager.shutdown()

    asyncio.run(run())
