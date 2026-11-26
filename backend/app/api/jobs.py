import asyncio
from collections.abc import AsyncIterator
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.schemas import CollectionJob, CreateJobRequest, ItemRecord, SourceType
from app.services.events import JobEventBroker
from app.services.jobs import (
    JobConflictError,
    JobManager,
    UnsupportedCollectionMethodError,
)
from app.storage import get_job, list_items, list_jobs


router = APIRouter(prefix="/api/jobs", tags=["jobs"])


def _job_manager(request: Request) -> JobManager:
    manager = getattr(request.app.state, "job_manager", None)
    if not isinstance(manager, JobManager):
        raise HTTPException(status_code=503, detail="Job service is not available.")
    return manager


@router.post("", response_model=CollectionJob, status_code=202)
async def create_collection_job(
    payload: CreateJobRequest,
    request: Request,
) -> CollectionJob:
    try:
        return await _job_manager(request).submit(payload)
    except UnsupportedCollectionMethodError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except JobConflictError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except RuntimeError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@router.get("", response_model=list[CollectionJob])
def list_collection_jobs(
    request: Request,
    source_type: SourceType | None = None,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[CollectionJob]:
    manager = _job_manager(request)
    return list_jobs(
        source_type.value if source_type is not None else None,
        limit,
        manager.db_path,
    )


@router.get("/{job_id}", response_model=CollectionJob)
def get_collection_job(job_id: UUID, request: Request) -> CollectionJob:
    manager = _job_manager(request)
    job = get_job(job_id, manager.db_path)
    if job is None:
        raise HTTPException(status_code=404, detail="Collection job not found.")
    return job


@router.get("/{job_id}/items", response_model=list[ItemRecord])
def get_collection_items(job_id: UUID, request: Request) -> list[ItemRecord]:
    manager = _job_manager(request)
    if get_job(job_id, manager.db_path) is None:
        raise HTTPException(status_code=404, detail="Collection job not found.")
    return list_items(job_id, manager.db_path)


@router.get("/{job_id}/events")
async def stream_job_events(
    job_id: UUID,
    request: Request,
) -> StreamingResponse:
    manager = _job_manager(request)
    if get_job(job_id, manager.db_path) is None:
        raise HTTPException(status_code=404, detail="Collection job not found.")

    broker = manager.events
    if not broker.has_channel(job_id):
        raise HTTPException(
            status_code=410,
            detail="This job's in-memory event stream is no longer available.",
        )
    last_event_id = request.headers.get("last-event-id")
    try:
        cursor = int(last_event_id) if last_event_id else 0
    except ValueError as error:
        raise HTTPException(
            status_code=400,
            detail="Last-Event-ID must be a non-negative integer.",
        ) from error
    if cursor < 0:
        raise HTTPException(
            status_code=400,
            detail="Last-Event-ID must be a non-negative integer.",
        )
    latest_event_id = broker.last_event_id(job_id)
    if latest_event_id is None or cursor > latest_event_id:
        raise HTTPException(
            status_code=400,
            detail="Last-Event-ID is newer than the available event stream.",
        )

    async def event_stream() -> AsyncIterator[str]:
        current_id = cursor
        while True:
            if await request.is_disconnected():
                return
            try:
                next_event = await asyncio.wait_for(
                    broker.next_event(job_id, current_id),
                    timeout=15.0,
                )
            except asyncio.TimeoutError:
                yield ": keep-alive\n\n"
                continue
            if next_event is None:
                return
            current_id, event = next_event
            yield (
                f"id: {current_id}\n"
                f"event: {event.event.value}\n"
                f"data: {event.model_dump_json()}\n\n"
            )

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )

