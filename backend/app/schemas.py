from datetime import datetime, timezone
from enum import Enum
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class CollectionMethod(str, Enum):
    API = "api"
    CRAWL = "crawl"
    BOTH = "both"


class ItemMethod(str, Enum):
    API = "api"
    CRAWL = "crawl"


class SourceType(str, Enum):
    LIVE = "live"
    PREFETCHED = "prefetched"


class JobStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ItemStatus(str, Enum):
    OK = "ok"
    ERROR = "error"


class JobEventType(str, Enum):
    JOB_STARTED = "job_started"
    ITEM_COLLECTED = "item_collected"
    ITEM_FAILED = "item_failed"
    PROGRESS = "progress"
    QUOTA_UPDATE = "quota_update"
    METHOD_SWITCHED = "method_switched"
    JOB_FINISHED = "job_finished"
    JOB_FAILED = "job_failed"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    @field_validator("*", mode="after")
    @classmethod
    def normalize_timestamps(cls, value: Any) -> Any:
        if isinstance(value, datetime):
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError("Timestamps must include a timezone.")
            return value.astimezone(timezone.utc)
        return value


class CollectionJob(ContractModel):
    id: UUID = Field(default_factory=uuid4)
    query: str = Field(min_length=1)
    max_items: int = Field(gt=0)
    methods: CollectionMethod
    status: JobStatus = JobStatus.QUEUED
    source_type: SourceType = SourceType.LIVE
    created_at: datetime = Field(default_factory=utc_now)
    collected_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    api_quota_used: int = Field(default=0, ge=0)
    error_summary: str | None = None

    @field_validator("query")
    @classmethod
    def strip_query(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Query must not be empty.")
        return value

    @model_validator(mode="after")
    def validate_status_timestamps(self) -> "CollectionJob":
        terminal_statuses = {JobStatus.DONE, JobStatus.FAILED, JobStatus.CANCELLED}
        if self.status in terminal_statuses and self.finished_at is None:
            raise ValueError("Finished jobs must have finished_at.")
        started_statuses = {JobStatus.RUNNING, JobStatus.DONE, JobStatus.FAILED}
        if self.status in started_statuses and self.started_at is None:
            raise ValueError("Started jobs must have started_at.")
        return self


class CreateJobRequest(ContractModel):
    query: str = Field(min_length=1)
    max_items: int = Field(gt=0)
    methods: CollectionMethod

    @field_validator("query")
    @classmethod
    def strip_query(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Query must not be empty.")
        return value


class ItemRecord(ContractModel):
    id: UUID = Field(default_factory=uuid4)
    job_id: UUID
    video_id: str = Field(min_length=1)
    method: ItemMethod
    source_type: SourceType
    collected_at: datetime
    url: str = Field(min_length=1)
    title: str | None = None
    description: str | None = None
    channel_id: str | None = None
    channel_title: str | None = None
    published_at: datetime | None = None
    view_count: int | None = Field(default=None, ge=0)
    like_count: int | None = Field(default=None, ge=0)
    comment_count: int | None = Field(default=None, ge=0)
    thumbnail_url: str | None = None
    platform_ad_label: bool | None = None
    platform_ad_label_source: str | None = None
    raw_path: str | None = None
    capture_path: str | None = None
    status: ItemStatus
    error_message: str | None = None

    @model_validator(mode="after")
    def validate_status_error(self) -> "ItemRecord":
        if self.status is ItemStatus.ERROR and not self.error_message:
            raise ValueError("Failed items must have an error_message.")
        if self.status is ItemStatus.OK and self.error_message is not None:
            raise ValueError("Successful items must not have an error_message.")
        return self


class ProgressEventData(ContractModel):
    collected: int = Field(ge=0)
    target: int = Field(ge=0)
    ok: int = Field(ge=0)
    error: int = Field(ge=0)
    elapsed_sec: float = Field(ge=0)


class JobEvent(ContractModel):
    event: JobEventType
    job_id: UUID
    occurred_at: datetime = Field(default_factory=utc_now)
    data: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_progress_data(self) -> "JobEvent":
        if self.event is JobEventType.PROGRESS:
            ProgressEventData.model_validate(self.data)
        return self
