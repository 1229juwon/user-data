import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
DATABASE_PATH = DATA_DIR / "app.db"
SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE collection_jobs (
    id TEXT PRIMARY KEY,
    query TEXT NOT NULL CHECK (length(trim(query)) > 0),
    max_items INTEGER NOT NULL CHECK (max_items > 0),
    methods TEXT NOT NULL CHECK (methods IN ('api', 'crawl', 'both')),
    status TEXT NOT NULL CHECK (
        status IN ('queued', 'running', 'done', 'failed', 'cancelled')
    ),
    source_type TEXT NOT NULL CHECK (source_type IN ('live', 'prefetched')),
    created_at TEXT NOT NULL,
    collected_at TEXT,
    started_at TEXT,
    finished_at TEXT,
    api_quota_used INTEGER NOT NULL DEFAULT 0 CHECK (api_quota_used >= 0),
    error_summary TEXT
);

CREATE TABLE items (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES collection_jobs(id) ON DELETE CASCADE,
    video_id TEXT NOT NULL CHECK (length(video_id) > 0),
    method TEXT NOT NULL CHECK (method IN ('api', 'crawl')),
    source_type TEXT NOT NULL CHECK (source_type IN ('live', 'prefetched')),
    collected_at TEXT NOT NULL,
    url TEXT NOT NULL CHECK (length(url) > 0),
    title TEXT,
    description TEXT,
    channel_id TEXT,
    channel_title TEXT,
    published_at TEXT,
    view_count INTEGER CHECK (view_count IS NULL OR view_count >= 0),
    like_count INTEGER CHECK (like_count IS NULL OR like_count >= 0),
    comment_count INTEGER CHECK (comment_count IS NULL OR comment_count >= 0),
    thumbnail_url TEXT,
    platform_ad_label INTEGER CHECK (
        platform_ad_label IS NULL OR platform_ad_label IN (0, 1)
    ),
    platform_ad_label_source TEXT,
    raw_path TEXT,
    capture_path TEXT,
    status TEXT NOT NULL CHECK (status IN ('ok', 'error')),
    error_message TEXT,
    CHECK (
        (status = 'ok' AND error_message IS NULL)
        OR (status = 'error' AND error_message IS NOT NULL)
    ),
    UNIQUE (job_id, video_id, method)
);

CREATE INDEX idx_items_job_collected_at
    ON items(job_id, collected_at, id);
CREATE INDEX idx_items_video_id
    ON items(video_id);
"""


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path, timeout=5)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    return connection


def initialize_database(db_path: Path = DATABASE_PATH) -> None:
    db_path = Path(db_path)
    connection = _connect(db_path)
    try:
        connection.execute("BEGIN IMMEDIATE")
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError(
                f"Database schema version {version} is newer than supported "
                f"version {SCHEMA_VERSION}."
            )
        if version == 0:
            for statement in _SCHEMA.split(";"):
                if statement.strip():
                    connection.execute(statement)
            connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


@contextmanager
def database_session(db_path: Path = DATABASE_PATH) -> Iterator[sqlite3.Connection]:
    initialize_database(db_path)
    connection = _connect(Path(db_path))
    try:
        with connection:
            yield connection
    finally:
        connection.close()
