import json
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from app.schemas import ItemRecord
from app.services.jobs import JobManager
from app.services.video_download import (
    InvalidVideoIdError,
    VideoDownloadBusyError,
    VideoDownloader,
)
from app.storage import get_item, resolve_data_file


router = APIRouter(prefix="/api/items", tags=["items"])


def _manager(request: Request) -> JobManager:
    manager = getattr(request.app.state, "job_manager", None)
    if not isinstance(manager, JobManager):
        raise HTTPException(status_code=503, detail="Job service is not available.")
    return manager


def _item_or_404(item_id: UUID, request: Request) -> tuple[ItemRecord, JobManager]:
    manager = _manager(request)
    item = get_item(item_id, manager.db_path)
    if item is None:
        raise HTTPException(status_code=404, detail="Item not found.")
    return item, manager


@router.get("/{item_id}", response_model=ItemRecord)
def get_collected_item(item_id: UUID, request: Request) -> ItemRecord:
    item, _ = _item_or_404(item_id, request)
    return item


@router.get("/{item_id}/raw")
def get_item_raw_json(item_id: UUID, request: Request) -> JSONResponse:
    item, manager = _item_or_404(item_id, request)
    if item.raw_path is None:
        raise HTTPException(status_code=404, detail="This item has no raw JSON.")
    try:
        path = resolve_data_file(item.raw_path, "raw", manager.project_root)
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as error:
        raise HTTPException(status_code=404, detail="Raw JSON file is not readable.") from error
    return JSONResponse(payload)


@router.get("/{item_id}/capture")
def get_item_capture(item_id: UUID, request: Request) -> FileResponse:
    item, manager = _item_or_404(item_id, request)
    if item.capture_path is None:
        raise HTTPException(status_code=404, detail="This item has no page capture.")
    try:
        path = resolve_data_file(item.capture_path, "captures", manager.project_root)
    except ValueError as error:
        raise HTTPException(status_code=404, detail="Capture path is invalid.") from error
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Capture file is missing.")
    return FileResponse(path)


def _downloader(request: Request) -> VideoDownloader:
    downloader = getattr(request.app.state, "video_downloader", None)
    if not isinstance(downloader, VideoDownloader):
        raise HTTPException(status_code=503, detail="Video download service is not available.")
    return downloader


@router.get("/{item_id}/video/status")
def get_item_video_status(item_id: UUID, request: Request) -> dict[str, object]:
    item, _ = _item_or_404(item_id, request)
    try:
        return _downloader(request).status(item.video_id).to_dict()
    except InvalidVideoIdError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@router.post("/{item_id}/video", status_code=202)
async def start_item_video_download(item_id: UUID, request: Request) -> dict[str, object]:
    item, _ = _item_or_404(item_id, request)
    try:
        status = await _downloader(request).start(item.video_id)
    except InvalidVideoIdError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except VideoDownloadBusyError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return status.to_dict()


@router.get("/{item_id}/video")
def get_item_video_file(item_id: UUID, request: Request) -> FileResponse:
    item, _ = _item_or_404(item_id, request)
    try:
        path = _downloader(request).media_path(item.video_id)
    except InvalidVideoIdError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if path is None:
        raise HTTPException(status_code=404, detail="Downloaded video file is missing.")
    return FileResponse(path, filename=path.name)
