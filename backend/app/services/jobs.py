import asyncio
import sqlite3
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from uuid import UUID

from app.collectors.youtube_api import (
    CollectedItem,
    YouTubeApiClient,
    YouTubeApiCollector,
    YouTubeApiError,
)
from app.config import youtube_api_key
from app.db import DATABASE_PATH, PROJECT_ROOT
from app.schemas import (
    CollectionJob,
    CollectionMethod,
    CreateJobRequest,
    JobEvent,
    JobEventType,
    JobStatus,
    ProgressEventData,
    utc_now,
)
from app.services.events import JobEventBroker
from app.storage import create_job, save_item, update_job


ClientFactory = Callable[
    [str, Callable[[str, int, bool], Awaitable[None]]],
    YouTubeApiClient,
]
ApiKeyProvider = Callable[[], str]


class JobConflictError(Exception):
    pass


class UnsupportedCollectionMethodError(Exception):
    pass


class JobManager:
    def __init__(
        self,
        *,
        event_broker: JobEventBroker | None = None,
        db_path: Path = DATABASE_PATH,
        project_root: Path = PROJECT_ROOT,
        api_key_provider: ApiKeyProvider = youtube_api_key,
        client_factory: ClientFactory | None = None,
    ) -> None:
        self.events = event_broker or JobEventBroker()
        self.db_path = db_path
        self.project_root = project_root
        self._api_key_provider = api_key_provider
        self._client_factory = client_factory or (
            lambda key, callback: YouTubeApiClient(
                key,
                on_quota_used=callback,
            )
        )
        self._active_job_id: UUID | None = None
        self._tasks: dict[UUID, asyncio.Task[None]] = {}
        self._lock = asyncio.Lock()

    async def submit(self, request: CreateJobRequest) -> CollectionJob:
        if request.methods is not CollectionMethod.API:
            raise UnsupportedCollectionMethodError(
                "Only API collection is available in this step."
            )
        api_key = self._api_key_provider()
        async with self._lock:
            if self._active_job_id is not None:
                raise JobConflictError("Another collection job is already running.")
            started_at = utc_now()
            job = CollectionJob(
                query=request.query,
                max_items=request.max_items,
                methods=request.methods,
                status=JobStatus.RUNNING,
                created_at=started_at,
                collected_at=started_at,
                started_at=started_at,
            )
            job = create_job(job, self.db_path)
            self.events.open(job.id)
            self._active_job_id = job.id
            self._tasks[job.id] = asyncio.create_task(self._run(job, api_key))
        return job

    async def wait_for_job(self, job_id: UUID) -> None:
        task = self._tasks.get(job_id)
        if task is not None:
            await task

    async def shutdown(self) -> None:
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _run(self, job: CollectionJob, api_key: str) -> None:
        started_at = time.perf_counter()
        current_job = job
        counts = {"ok": 0, "error": 0}
        quota_used = 0
        client: YouTubeApiClient | None = None

        async def record_quota(
            method: str,
            units: int,
            confirmed: bool,
        ) -> None:
            nonlocal current_job, quota_used
            if confirmed:
                quota_used += units
                current_job = current_job.model_copy(
                    update={"api_quota_used": quota_used}
                )
                update_job(current_job, self.db_path)
            await self._publish(
                job.id,
                JobEventType.QUOTA_UPDATE,
                {
                    "api_quota_used": quota_used,
                    "request_method": method,
                    "request_cost": units,
                    "confirmed": confirmed,
                },
            )

        try:
            await self._publish(
                job.id,
                JobEventType.JOB_STARTED,
                {"query": job.query, "target": job.max_items, "method": "api"},
            )
            await self._publish_progress(job, counts, started_at)
            client = self._client_factory(api_key, record_quota)
            collector = YouTubeApiCollector(client)
            async for result in collector.collect(
                query=job.query,
                job_id=job.id,
                max_items=job.max_items,
            ):
                await self._persist_result(result, counts)
                await self._publish(
                    job.id,
                    (
                        JobEventType.ITEM_COLLECTED
                        if result.item.status.value == "ok"
                        else JobEventType.ITEM_FAILED
                    ),
                    {
                        "item_id": str(result.item.id),
                        "video_id": result.item.video_id,
                        "method": result.item.method.value,
                        "source_type": result.item.source_type.value,
                        "status": result.item.status.value,
                        "error_message": result.item.error_message,
                    },
                )
                await self._publish_progress(job, counts, started_at)

            current_job = current_job.model_copy(
                update={
                    "status": JobStatus.DONE,
                    "finished_at": utc_now(),
                    "error_summary": None,
                }
            )
            update_job(current_job, self.db_path)
            await self._publish(
                job.id,
                JobEventType.JOB_FINISHED,
                {
                    "status": JobStatus.DONE.value,
                    "collected": counts["ok"] + counts["error"],
                    "ok": counts["ok"],
                    "error": counts["error"],
                    "api_quota_used": quota_used,
                },
            )
        except asyncio.CancelledError:
            await self._fail_job(
                current_job,
                RuntimeError("The backend stopped before collection completed."),
                counts,
                quota_used,
            )
            raise
        except YouTubeApiError as error:
            await self._fail_job(current_job, error, counts, quota_used)
        except (sqlite3.Error, OSError, ValueError) as error:
            await self._fail_job(
                current_job,
                RuntimeError(f"Collection storage failed: {error}"),
                counts,
                quota_used,
            )
        finally:
            try:
                if client is not None:
                    await client.close()
            finally:
                await self.events.finish(job.id)
                async with self._lock:
                    self._active_job_id = None
                    self._tasks.pop(job.id, None)

    async def _persist_result(
        self,
        result: CollectedItem,
        counts: dict[str, int],
    ) -> None:
        save_item(
            result.item,
            raw_json=result.raw_json,
            db_path=self.db_path,
            project_root=self.project_root,
        )
        counts[result.item.status.value] += 1

    async def _publish_progress(
        self,
        job: CollectionJob,
        counts: dict[str, int],
        started_at: float,
    ) -> None:
        progress = ProgressEventData(
            collected=counts["ok"] + counts["error"],
            target=job.max_items,
            ok=counts["ok"],
            error=counts["error"],
            elapsed_sec=max(0.0, time.perf_counter() - started_at),
        )
        await self._publish(
            job.id,
            JobEventType.PROGRESS,
            progress.model_dump(),
        )

    async def _publish(
        self,
        job_id: UUID,
        event_type: JobEventType,
        data: dict[str, Any],
    ) -> None:
        await self.events.publish(
            JobEvent(event=event_type, job_id=job_id, data=data)
        )

    async def _fail_job(
        self,
        job: CollectionJob,
        error: Exception,
        counts: dict[str, int],
        quota_used: int,
    ) -> None:
        summary = str(error)
        failed_job = job.model_copy(
            update={
                "status": JobStatus.FAILED,
                "finished_at": utc_now(),
                "error_summary": summary,
            }
        )
        update_job(failed_job, self.db_path)
        await self._publish(
            job.id,
            JobEventType.JOB_FAILED,
            {
                "status": JobStatus.FAILED.value,
                "error_summary": summary,
                "collected": counts["ok"] + counts["error"],
                "ok": counts["ok"],
                "error": counts["error"],
                "api_quota_used": quota_used,
            },
        )
