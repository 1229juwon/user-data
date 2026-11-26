"""Storage contract tests using synthetic fixtures only."""

import json
import sqlite3
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.db import initialize_database
from app.schemas import (
    CollectionJob,
    CollectionMethod,
    ItemMethod,
    ItemRecord,
    ItemStatus,
    JobEvent,
    JobEventType,
    JobStatus,
    SourceType,
)
from app.storage import create_job, get_job, list_items, save_item, update_job


def timestamp(day: int) -> datetime:
    return datetime(2026, 11, day, 9, 0, tzinfo=timezone.utc)


def make_job() -> CollectionJob:
    return CollectionJob(
        id=uuid4(),
        query="테스트 검색어",
        max_items=10,
        methods=CollectionMethod.BOTH,
        created_at=timestamp(25),
    )


def make_item(
    job_id,
    *,
    collected_at: datetime,
    video_id: str = "video-1",
) -> ItemRecord:
    return ItemRecord(
        id=uuid4(),
        job_id=job_id,
        video_id=video_id,
        method=ItemMethod.API,
        source_type=SourceType.LIVE,
        collected_at=collected_at,
        url=f"https://www.youtube.com/watch?v={video_id}",
        status=ItemStatus.OK,
    )


def test_initialize_database_creates_contract_tables(tmp_path) -> None:
    db_path = tmp_path / "data" / "app.db"
    initialize_database(db_path)

    with sqlite3.connect(db_path) as connection:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }

    assert version == 1
    assert {"collection_jobs", "items"} <= tables


def test_job_collection_time_defaults_to_creation_time(tmp_path) -> None:
    db_path = tmp_path / "data" / "app.db"
    job = make_job()
    create_job(job, db_path)

    save_item(
        make_item(job.id, collected_at=timestamp(26)),
        db_path=db_path,
        project_root=tmp_path,
    )

    running_job = job.model_copy(
        update={
            "status": JobStatus.RUNNING,
            "source_type": SourceType.PREFETCHED,
            "started_at": timestamp(26),
        }
    )
    update_job(running_job, db_path)
    stored_job = get_job(job.id, db_path)

    assert stored_job is not None
    # source_type is fixed at creation; update_job must not relabel a live job.
    assert stored_job.source_type is SourceType.LIVE
    assert stored_job.collected_at == timestamp(25)
    assert stored_job.status is JobStatus.RUNNING


def test_save_item_persists_raw_json_and_preserves_job_start_time(tmp_path) -> None:
    db_path = tmp_path / "data" / "app.db"
    job = make_job()
    create_job(job, db_path)

    first_item = save_item(
        make_item(job.id, collected_at=timestamp(26)),
        raw_json={"title": "실제 원본 값", "count": 12},
        db_path=db_path,
        project_root=tmp_path,
    )
    second_item = save_item(
        make_item(job.id, collected_at=timestamp(27), video_id="video-2"),
        db_path=db_path,
        project_root=tmp_path,
    )
    crawl_item = save_item(
        make_item(job.id, collected_at=timestamp(27)).model_copy(
            update={"method": ItemMethod.CRAWL}
        ),
        db_path=db_path,
        project_root=tmp_path,
    )
    stored_job = get_job(job.id, db_path)
    stored_items = list_items(job.id, db_path)

    assert first_item.raw_path is not None
    raw_file = tmp_path / first_item.raw_path
    assert json.loads(raw_file.read_text(encoding="utf-8")) == {
        "title": "실제 원본 값",
        "count": 12,
    }
    assert second_item.raw_path is None
    assert crawl_item.platform_ad_label is None
    assert stored_job is not None
    assert stored_job.collected_at == timestamp(25)
    assert {item.video_id for item in stored_items} == {"video-1", "video-2"}
    assert {
        item.method for item in stored_items if item.video_id == "video-1"
    } == {ItemMethod.API, ItemMethod.CRAWL}
    assert all(item.platform_ad_label is None for item in stored_items)


def test_duplicate_item_rolls_back_raw_file(tmp_path) -> None:
    db_path = tmp_path / "data" / "app.db"
    job = make_job()
    create_job(job, db_path)
    save_item(
        make_item(job.id, collected_at=timestamp(26)),
        raw_json={"attempt": 1},
        db_path=db_path,
        project_root=tmp_path,
    )

    with pytest.raises(sqlite3.IntegrityError):
        save_item(
            make_item(job.id, collected_at=timestamp(27)),
            raw_json={"attempt": 2},
            db_path=db_path,
            project_root=tmp_path,
        )

    assert len(list((tmp_path / "data" / "raw").glob("*.json"))) == 1
    assert len(list_items(job.id, db_path)) == 1


def test_item_requires_existing_job_and_cleans_raw_file(tmp_path) -> None:
    db_path = tmp_path / "data" / "app.db"
    item = make_item(uuid4(), collected_at=timestamp(26))

    with pytest.raises(sqlite3.IntegrityError):
        save_item(
            item,
            raw_json={"orphan": True},
            db_path=db_path,
            project_root=tmp_path,
        )

    raw_directory = tmp_path / "data" / "raw"
    assert not list(raw_directory.glob("*.json"))


def test_invalid_paths_and_progress_events_are_rejected(tmp_path) -> None:
    job = make_job()
    create_job(job, tmp_path / "data" / "app.db")
    item = make_item(
        job.id,
        collected_at=timestamp(26),
    ).model_copy(update={"capture_path": "data/captures/../../outside.png"})

    with pytest.raises(ValueError, match="relative|inside"):
        save_item(
            item,
            raw_json={"should_not_be_written": True},
            db_path=tmp_path / "data" / "app.db",
            project_root=tmp_path,
        )

    with pytest.raises(ValidationError):
        JobEvent(
            event=JobEventType.PROGRESS,
            job_id=job.id,
            data={"collected": 1, "target": 10},
        )


def test_job_contract_rejects_terminal_status_without_timestamps() -> None:
    with pytest.raises(ValidationError):
        CollectionJob(
            query="검색어",
            max_items=10,
            methods=CollectionMethod.API,
            status=JobStatus.DONE,
        )


def test_queued_job_can_be_cancelled_before_start() -> None:
    job = make_job()
    cancelled_job = CollectionJob(
        **{
            **job.model_dump(),
            "status": JobStatus.CANCELLED,
            "finished_at": timestamp(26),
        }
    )

    assert cancelled_job.status is JobStatus.CANCELLED
    assert cancelled_job.started_at is None
