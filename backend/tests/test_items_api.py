"""Item detail/raw/capture endpoint tests (fixture data in tmp_path only)."""

from uuid import uuid4

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.api.items import get_collected_item, get_item_capture, get_item_raw_json
from app.api.jobs import list_collection_jobs
from app.main import app
from app.schemas import CollectionJob, ItemRecord, SourceType, utc_now
from app.services.jobs import JobManager
from app.storage import create_job, resolve_data_file, save_item


def make_request() -> Request:
    return Request({"type": "http", "app": app, "headers": [], "method": "GET", "path": "/"})


def setup(tmp_path, capture: str | None = None):
    manager = JobManager(db_path=tmp_path / "data" / "app.db", project_root=tmp_path)
    app.state.job_manager = manager
    job = create_job(
        CollectionJob(query="fixture", max_items=1, methods="crawl", source_type=SourceType.PREFETCHED),
        manager.db_path,
    )
    item = save_item(
        ItemRecord(
            job_id=job.id,
            video_id="fixture-a",
            method="crawl",
            source_type=SourceType.PREFETCHED,
            collected_at=utc_now(),
            url="https://www.youtube.com/watch?v=fixture-a",
            capture_path=capture,
            status="ok",
        ),
        raw_json={"fixture": True},
        db_path=manager.db_path,
        project_root=tmp_path,
    )
    return manager, job, item


def test_item_detail_raw_and_job_filter(tmp_path) -> None:
    _, job, item = setup(tmp_path)
    request = make_request()
    assert get_collected_item(item.id, request).video_id == "fixture-a"
    assert get_item_raw_json(item.id, request).body == b'{"fixture":true}'
    assert [j.id for j in list_collection_jobs(request, SourceType.PREFETCHED, 100)] == [job.id]
    assert list_collection_jobs(request, SourceType.LIVE, 100) == []
    with pytest.raises(HTTPException) as missing:
        get_collected_item(uuid4(), request)
    assert missing.value.status_code == 404


def test_capture_served_only_from_captures_dir(tmp_path) -> None:
    captures = tmp_path / "data" / "captures"
    captures.mkdir(parents=True)
    (captures / "fixture.png").write_bytes(b"fixture")
    _, _, item = setup(tmp_path, capture="data/captures/fixture.png")
    response = get_item_capture(item.id, make_request())
    assert str(response.path).endswith("fixture.png")
    with pytest.raises(ValueError):
        resolve_data_file("data/captures/../raw/x.json", "captures", tmp_path)
