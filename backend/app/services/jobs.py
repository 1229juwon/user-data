import asyncio
import sqlite3
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

from app.collectors.youtube_api import (
    QUOTA_ERROR_REASONS,
    CollectedItem,
    YouTubeApiClient,
    YouTubeApiCollector,
    YouTubeApiError,
)
from app.config import youtube_api_keys
from app.db import DATABASE_PATH, PROJECT_ROOT
from app.schemas import (
    CollectionJob,
    CollectionMethod,
    CreateJobRequest,
    ItemMethod,
    ItemRecord,
    ItemStatus,
    JobEvent,
    JobEventType,
    JobStatus,
    ProgressEventData,
    SourceType,
    utc_now,
)
from app.services.crawl import CrawlProcess, CrawlWorkerError
from app.services.events import JobEventBroker
from app.services.lock import CollectionLock
from app.storage import create_job, save_item, update_job


ClientFactory = Callable[
    [list[str], Callable[[str, int, bool], Awaitable[None]]],
    YouTubeApiClient,
]
# 기본 키 → 보조 키 순서의 키 목록(단일 문자열도 허용).
ApiKeyProvider = Callable[[], str | Sequence[str]]

# QUOTA_ERROR_REASONS(youtube_api.py): 모든 API 키가 한도 초과이면
# API 단독 모드에서는 크롤링 경로로 전환한다(CLAUDE.md 6장).


class CrawlSource(Protocol):
    def messages(self) -> AsyncIterator[dict[str, Any]]: ...


CrawlFactory = Callable[[str, int, Path, str, list[str] | None], CrawlSource]


class JobConflictError(Exception):
    pass


class UnsupportedCollectionMethodError(Exception):
    pass


class CrawlPathError(Exception):
    """크롤링 경로가 차단·구조 변경·워커 오류로 중단됨."""


def _default_crawl_factory(
    query: str,
    max_items: int,
    captures_dir: Path,
    prefix: str,
    video_ids: list[str] | None,
) -> CrawlSource:
    return CrawlProcess(
        query=query,
        max_items=max_items,
        captures_dir=captures_dir,
        capture_prefix=prefix,
        video_ids=video_ids,
    )


class _RunState:
    def __init__(self, job: CollectionJob, target: int) -> None:
        self.job = job
        self.target = target
        self.ok = 0
        self.error = 0
        self.quota_used = 0
        self.started = time.perf_counter()
        self.path_errors: list[str] = []
        self.crawl_pages_used = 0
        self.api_video_ids: list[str] = []
        self.crawl_page_limit: int | None = None

    @property
    def collected(self) -> int:
        return self.ok + self.error


class JobManager:
    def __init__(
        self,
        *,
        event_broker: JobEventBroker | None = None,
        db_path: Path = DATABASE_PATH,
        project_root: Path = PROJECT_ROOT,
        api_key_provider: ApiKeyProvider = youtube_api_keys,
        client_factory: ClientFactory | None = None,
        crawl_factory: CrawlFactory | None = None,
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
        self._crawl_factory = crawl_factory or _default_crawl_factory
        self._active_job_id: UUID | None = None
        self._tasks: dict[UUID, asyncio.Task[None]] = {}
        self._lock = asyncio.Lock()
        self._process_lock = CollectionLock(project_root / "data" / ".collection.lock")

    async def submit(
        self,
        request: CreateJobRequest,
        *,
        source_type: SourceType = SourceType.LIVE,
    ) -> CollectionJob:
        api_key: list[str] | None = None
        if request.methods in (CollectionMethod.API, CollectionMethod.BOTH):
            provided = self._api_key_provider()
            api_key = [provided] if isinstance(provided, str) else list(provided)
        async with self._lock:
            if self._active_job_id is not None:
                raise JobConflictError("Another collection job is already running.")
            if not self._process_lock.try_acquire():
                raise JobConflictError(
                    "다른 프로세스(서버 또는 사전 수집 스크립트)에서 수집 작업이 실행 중입니다."
                )
            started_at = utc_now()
            job = CollectionJob(
                query=request.query,
                max_items=request.max_items,
                methods=request.methods,
                status=JobStatus.RUNNING,
                source_type=source_type,
                created_at=started_at,
                collected_at=started_at,
                started_at=started_at,
            )
            try:
                job = create_job(job, self.db_path)
                self.events.open(job.id)
            except Exception:
                self._process_lock.release()
                raise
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

    async def _run(self, job: CollectionJob, api_key: list[str] | None) -> None:
        paths = (
            ["api", "crawl"]
            if job.methods is CollectionMethod.BOTH
            else [job.methods.value]
        )
        state = _RunState(job, job.max_items * len(paths))
        try:
            await self._publish(
                job.id,
                JobEventType.JOB_STARTED,
                {
                    "query": job.query,
                    "target": state.target,
                    "method": job.methods.value,
                    "paths": paths,
                },
            )
            await self._publish_progress(state)

            if job.methods is CollectionMethod.API:
                assert api_key is not None
                try:
                    await self._run_api(state, api_key)
                except YouTubeApiError as error:
                    if error.reason not in QUOTA_ERROR_REASONS:
                        raise
                    remaining = job.max_items - state.collected
                    await self._publish(
                        job.id,
                        JobEventType.METHOD_SWITCHED,
                        {
                            "from": "api",
                            "to": "crawl",
                            "reason": str(error),
                            "remaining": remaining,
                        },
                    )
                    state.path_errors.append(f"API: {error} → 크롤링 경로로 전환")
                    if remaining > 0:
                        await self._run_crawl(state, remaining)
            elif job.methods is CollectionMethod.CRAWL:
                await self._run_crawl(state, job.max_items)
            else:
                assert api_key is not None
                failed_paths = 0
                try:
                    await self._run_api(state, api_key)
                except YouTubeApiError as error:
                    failed_paths += 1
                    state.path_errors.append(f"API: {error}")
                    await self._publish(
                        job.id,
                        JobEventType.METHOD_SWITCHED,
                        {
                            "from": "api",
                            "to": "crawl",
                            "reason": str(error),
                            "failed_path": "api",
                            "crawl_target": (
                                "api_video_ids" if state.api_video_ids else "own_search"
                            ),
                        },
                    )
                try:
                    await self._run_crawl(
                        state, job.max_items, video_ids=state.api_video_ids or None
                    )
                except CrawlPathError as error:
                    failed_paths += 1
                    state.path_errors.append(f"크롤링: {error}")
                    await self._publish(
                        job.id,
                        JobEventType.METHOD_SWITCHED,
                        {
                            "from": "crawl",
                            "to": None,
                            "reason": str(error),
                            "failed_path": "crawl",
                        },
                    )
                if failed_paths == len(paths):
                    raise RuntimeError(" / ".join(state.path_errors))

            state.job = state.job.model_copy(
                update={
                    "status": JobStatus.DONE,
                    "finished_at": utc_now(),
                    "error_summary": " / ".join(state.path_errors) or None,
                    "api_quota_used": state.quota_used,
                }
            )
            update_job(state.job, self.db_path)
            await self._publish(
                job.id,
                JobEventType.JOB_FINISHED,
                {
                    "status": JobStatus.DONE.value,
                    "collected": state.collected,
                    "ok": state.ok,
                    "error": state.error,
                    "api_quota_used": state.quota_used,
                    "crawl_pages_used": state.crawl_pages_used,
                    "path_errors": state.path_errors,
                },
            )
        except asyncio.CancelledError:
            await self._fail_job(
                state,
                RuntimeError("The backend stopped before collection completed."),
            )
            raise
        except (YouTubeApiError, CrawlPathError, RuntimeError) as error:
            await self._fail_job(state, error)
        except (sqlite3.Error, OSError, ValueError) as error:
            await self._fail_job(
                state,
                RuntimeError(f"Collection storage failed: {error}"),
            )
        finally:
            await self.events.finish(job.id)
            async with self._lock:
                self._active_job_id = None
                self._tasks.pop(job.id, None)
                self._process_lock.release()

    async def _run_api(self, state: _RunState, api_key: list[str]) -> None:
        job = state.job

        async def record_quota(method: str, units: int, confirmed: bool) -> None:
            if confirmed:
                state.quota_used += units
                state.job = state.job.model_copy(
                    update={"api_quota_used": state.quota_used}
                )
                update_job(state.job, self.db_path)
            await self._publish(
                job.id,
                JobEventType.QUOTA_UPDATE,
                {
                    "api_quota_used": state.quota_used,
                    "request_method": method,
                    "request_cost": units,
                    "confirmed": confirmed,
                    # 요청을 보낸 키의 라벨(main/sub)만 담는다. 키 값은 넣지 않는다.
                    "api_key": client.active_key_label,
                },
            )

        async def record_key_switch(previous: str, current: str, reason: str) -> None:
            state.path_errors.append(f"API: {reason} → 보조 키로 전환")
            await self._publish(
                job.id,
                JobEventType.METHOD_SWITCHED,
                {
                    "from": "api",
                    "to": "api",
                    "api_key_from": previous,
                    "api_key_to": current,
                    "reason": reason,
                },
            )

        client = self._client_factory(api_key, record_quota)
        client.on_key_switched = record_key_switch
        try:
            collector = YouTubeApiCollector(client, source_type=job.source_type)
            async for result in collector.collect(
                query=job.query,
                job_id=job.id,
                max_items=job.max_items,
            ):
                state.api_video_ids.append(result.item.video_id)
                await self._store_and_publish(state, result.item, result.raw_json)
        finally:
            await client.close()

    async def _run_crawl(
        self,
        state: _RunState,
        max_items: int,
        *,
        video_ids: list[str] | None = None,
    ) -> None:
        job = state.job
        captures_dir = self.project_root / "data" / "captures"
        source = self._crawl_factory(
            job.query, max_items, captures_dir, str(job.id)[:8], video_ids
        )
        try:
            async for message in source.messages():
                kind = message.get("type")
                if kind == "page":
                    pages_used = message.get("pages_used")
                    if isinstance(pages_used, int):
                        state.crawl_pages_used = pages_used
                    page_limit = message.get("page_limit")
                    if isinstance(page_limit, int):
                        state.crawl_page_limit = page_limit
                elif kind == "item":
                    await self._store_crawl_item(state, message, ok=True)
                elif kind == "item_error":
                    await self._store_crawl_item(state, message, ok=False)
                elif kind == "fatal":
                    raise CrawlPathError(str(message.get("error") or "크롤링 중단"))
                elif kind == "done":
                    pages_used = message.get("pages_used")
                    if isinstance(pages_used, int):
                        state.crawl_pages_used = pages_used
        except CrawlWorkerError as error:
            raise CrawlPathError(str(error)) from error

    async def _store_crawl_item(
        self, state: _RunState, message: dict[str, Any], *, ok: bool
    ) -> None:
        video_id = message.get("video_id")
        url = message.get("url")
        if not isinstance(video_id, str) or not video_id or not isinstance(url, str):
            raise CrawlPathError("크롤링 워커가 형식에 맞지 않는 결과를 보냈습니다.")
        raw = message.get("raw")
        raw_json = raw if isinstance(raw, dict) else None
        if ok:
            fields = message.get("fields")
            fields = fields if isinstance(fields, dict) else {}
            capture_file = message.get("capture_file")
            item = ItemRecord(
                job_id=state.job.id,
                video_id=video_id,
                method=ItemMethod.CRAWL,
                source_type=state.job.source_type,
                collected_at=utc_now(),
                url=url,
                title=fields.get("title"),
                description=fields.get("description"),
                channel_id=fields.get("channel_id"),
                channel_title=fields.get("channel_title"),
                published_at=fields.get("published_at"),
                view_count=fields.get("view_count"),
                like_count=fields.get("like_count"),
                comment_count=fields.get("comment_count"),
                thumbnail_url=fields.get("thumbnail_url"),
                platform_ad_label=fields.get("platform_ad_label"),
                platform_ad_label_source=fields.get("platform_ad_label_source"),
                capture_path=(
                    f"data/captures/{capture_file}"
                    if isinstance(capture_file, str) and capture_file
                    else None
                ),
                status=ItemStatus.OK,
            )
        else:
            item = ItemRecord(
                job_id=state.job.id,
                video_id=video_id,
                method=ItemMethod.CRAWL,
                source_type=state.job.source_type,
                collected_at=utc_now(),
                url=url,
                status=ItemStatus.ERROR,
                error_message=str(message.get("error") or "크롤링 수집 오류"),
            )
        await self._store_and_publish(
            state,
            item,
            raw_json,
            extra={
                "crawl_pages_used": state.crawl_pages_used,
                "crawl_page_limit": state.crawl_page_limit,
            },
        )

    async def _store_and_publish(
        self,
        state: _RunState,
        item: ItemRecord,
        raw_json: Any,
        extra: dict[str, Any] | None = None,
    ) -> None:
        saved = save_item(
            item,
            raw_json=raw_json,
            db_path=self.db_path,
            project_root=self.project_root,
        )
        if saved.status is ItemStatus.OK:
            state.ok += 1
        else:
            state.error += 1
        await self._publish(
            state.job.id,
            (
                JobEventType.ITEM_COLLECTED
                if saved.status is ItemStatus.OK
                else JobEventType.ITEM_FAILED
            ),
            {
                "item_id": str(saved.id),
                "video_id": saved.video_id,
                "method": saved.method.value,
                "source_type": saved.source_type.value,
                "status": saved.status.value,
                "error_message": saved.error_message,
                **(extra or {}),
            },
        )
        await self._publish_progress(state)

    async def _publish_progress(self, state: _RunState) -> None:
        progress = ProgressEventData(
            collected=state.collected,
            target=state.target,
            ok=state.ok,
            error=state.error,
            elapsed_sec=max(0.0, time.perf_counter() - state.started),
        )
        await self._publish(
            state.job.id,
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

    async def _fail_job(self, state: _RunState, error: Exception) -> None:
        summary = str(error)
        failed_job = state.job.model_copy(
            update={
                "status": JobStatus.FAILED,
                "finished_at": utc_now(),
                "error_summary": summary,
                "api_quota_used": state.quota_used,
            }
        )
        state.job = failed_job
        update_job(failed_job, self.db_path)
        await self._publish(
            failed_job.id,
            JobEventType.JOB_FAILED,
            {
                "status": JobStatus.FAILED.value,
                "error_summary": summary,
                "collected": state.collected,
                "ok": state.ok,
                "error": state.error,
                "api_quota_used": state.quota_used,
                "crawl_pages_used": state.crawl_pages_used,
            },
        )
