import json
import os
import sqlite3
import tempfile
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path, PurePosixPath
from typing import Any, Mapping
from uuid import UUID, uuid4

from app.db import DATABASE_PATH, PROJECT_ROOT, database_session
from app.schemas import CollectionJob, ItemRecord


_JOB_COLUMNS = (
    "id",
    "query",
    "max_items",
    "methods",
    "status",
    "source_type",
    "created_at",
    "collected_at",
    "started_at",
    "finished_at",
    "api_quota_used",
    "error_summary",
)

_ITEM_COLUMNS = (
    "id",
    "job_id",
    "video_id",
    "method",
    "source_type",
    "collected_at",
    "url",
    "title",
    "description",
    "channel_id",
    "channel_title",
    "published_at",
    "view_count",
    "like_count",
    "comment_count",
    "thumbnail_url",
    "platform_ad_label",
    "platform_ad_label_source",
    "raw_path",
    "capture_path",
    "status",
    "error_message",
)


def _serialize(value: Any) -> Any:
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Timestamps must include a timezone.")
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    if isinstance(value, (UUID, Enum)):
        return str(value.value if isinstance(value, Enum) else value)
    return value


def _model_values(model: CollectionJob | ItemRecord, columns: tuple[str, ...]) -> tuple[Any, ...]:
    values = model.model_dump(mode="python")
    return tuple(_serialize(values[column]) for column in columns)


def _validate_data_path(
    value: str,
    expected_directory: str,
    project_root: Path = PROJECT_ROOT,
) -> str:
    normalized = value.replace("\\", "/")
    relative = PurePosixPath(normalized)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("Stored file paths must be relative to the project root.")
    if not relative.parts or relative.parts[0] != "data" or len(relative.parts) < 3:
        raise ValueError("Stored file paths must be inside the data directory.")
    if relative.parts[1] != expected_directory:
        raise ValueError(f"File paths must be inside data/{expected_directory}/.")
    resolved = (project_root / Path(*relative.parts)).resolve()
    if not resolved.is_relative_to(
        (project_root / "data" / expected_directory).resolve()
    ):
        raise ValueError("Stored file paths must remain inside the data directory.")
    return relative.as_posix()


def _write_raw_json(
    item_id: UUID,
    payload: Mapping[str, Any],
    project_root: Path = PROJECT_ROOT,
) -> tuple[Path, str]:
    raw_directory = project_root / "data" / "raw"
    raw_directory.mkdir(parents=True, exist_ok=True)
    filename = f"{item_id}-{uuid4().hex}.json"
    final_path = raw_directory / filename
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=raw_directory,
            prefix=f".{filename}.",
            suffix=".tmp",
            delete=False,
        ) as raw_file:
            temporary_path = Path(raw_file.name)
            json.dump(payload, raw_file, ensure_ascii=False, indent=2, allow_nan=False)
            raw_file.write("\n")
            raw_file.flush()
            os.fsync(raw_file.fileno())
        os.replace(temporary_path, final_path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
    return final_path, f"data/raw/{filename}"


def create_job(job: CollectionJob, db_path: Path = DATABASE_PATH) -> CollectionJob:
    if job.collected_at is None:
        job = job.model_copy(update={"collected_at": job.created_at})
    placeholders = ", ".join("?" for _ in _JOB_COLUMNS)
    with database_session(db_path) as connection:
        connection.execute(
            f"INSERT INTO collection_jobs ({', '.join(_JOB_COLUMNS)}) "
            f"VALUES ({placeholders})",
            _model_values(job, _JOB_COLUMNS),
        )
    return job


def update_job(job: CollectionJob, db_path: Path = DATABASE_PATH) -> CollectionJob:
    # source_type은 생성 시점에 정해지며 이후 바꾸지 않는다.
    # (live로 수집한 작업을 prefetched로 다시 라벨링하지 않는다. CLAUDE.md 3장)
    mutable_columns = (
        "status",
        "started_at",
        "finished_at",
        "api_quota_used",
        "error_summary",
    )
    values = job.model_dump(mode="python")
    assignments = ", ".join(f"{column} = ?" for column in mutable_columns)
    parameters = tuple(_serialize(values[column]) for column in mutable_columns)
    with database_session(db_path) as connection:
        cursor = connection.execute(
            f"""
            UPDATE collection_jobs
            SET {assignments},
                collected_at = COALESCE(collected_at, ?)
            WHERE id = ?
            """,
            (*parameters, _serialize(job.collected_at), str(job.id)),
        )
        if cursor.rowcount != 1:
            raise LookupError(f"Collection job {job.id} does not exist.")
    return job


def get_job(job_id: UUID, db_path: Path = DATABASE_PATH) -> CollectionJob | None:
    with database_session(db_path) as connection:
        row = connection.execute(
            "SELECT * FROM collection_jobs WHERE id = ?", (str(job_id),)
        ).fetchone()
    return CollectionJob.model_validate(dict(row)) if row is not None else None


def save_item(
    item: ItemRecord,
    raw_json: Mapping[str, Any] | None = None,
    db_path: Path = DATABASE_PATH,
    project_root: Path = PROJECT_ROOT,
) -> ItemRecord:
    if item.capture_path is not None:
        _validate_data_path(item.capture_path, "captures", project_root)
    if raw_json is None and item.raw_path is not None:
        _validate_data_path(item.raw_path, "raw", project_root)

    created_raw_path: Path | None = None
    persisted_item = item
    if raw_json is not None:
        created_raw_path, raw_path = _write_raw_json(item.id, raw_json, project_root)
        persisted_item = item.model_copy(update={"raw_path": raw_path})

    placeholders = ", ".join("?" for _ in _ITEM_COLUMNS)
    try:
        with database_session(db_path) as connection:
            connection.execute(
                f"INSERT INTO items ({', '.join(_ITEM_COLUMNS)}) "
                f"VALUES ({placeholders})",
                _model_values(persisted_item, _ITEM_COLUMNS),
            )
            connection.execute(
                """
                UPDATE collection_jobs
                SET collected_at = COALESCE(collected_at, ?)
                WHERE id = ?
                """,
                (_serialize(persisted_item.collected_at), str(persisted_item.job_id)),
            )
    except Exception:
        if created_raw_path is not None:
            created_raw_path.unlink(missing_ok=True)
        raise
    return persisted_item


def list_items(job_id: UUID, db_path: Path = DATABASE_PATH) -> list[ItemRecord]:
    with database_session(db_path) as connection:
        rows = connection.execute(
            """
            SELECT * FROM items
            WHERE job_id = ?
            ORDER BY collected_at, id
            """,
            (str(job_id),),
        ).fetchall()
    return [ItemRecord.model_validate(dict(row)) for row in rows]


def list_jobs(
    source_type: str | None = None,
    limit: int = 100,
    db_path: Path = DATABASE_PATH,
) -> list[CollectionJob]:
    query = "SELECT * FROM collection_jobs"
    parameters: tuple[Any, ...] = ()
    if source_type is not None:
        query += " WHERE source_type = ?"
        parameters = (source_type,)
    query += " ORDER BY created_at DESC LIMIT ?"
    with database_session(db_path) as connection:
        rows = connection.execute(query, (*parameters, limit)).fetchall()
    return [CollectionJob.model_validate(dict(row)) for row in rows]


def get_item(item_id: UUID, db_path: Path = DATABASE_PATH) -> ItemRecord | None:
    with database_session(db_path) as connection:
        row = connection.execute(
            "SELECT * FROM items WHERE id = ?", (str(item_id),)
        ).fetchone()
    return ItemRecord.model_validate(dict(row)) if row is not None else None


def resolve_data_file(
    stored_path: str,
    expected_directory: str,
    project_root: Path = PROJECT_ROOT,
) -> Path:
    relative = _validate_data_path(stored_path, expected_directory, project_root)
    return project_root / Path(*PurePosixPath(relative).parts)
