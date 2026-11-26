import asyncio
from collections import deque
from dataclasses import dataclass, field
from uuid import UUID

from app.schemas import JobEvent


EVENT_BUFFER_SIZE = 1000
EVENT_CHANNEL_LIMIT = 50


@dataclass
class _JobChannel:
    condition: asyncio.Condition = field(default_factory=asyncio.Condition)
    events: deque[tuple[int, JobEvent]] = field(
        default_factory=lambda: deque(maxlen=EVENT_BUFFER_SIZE)
    )
    next_id: int = 1
    finished: bool = False


class JobEventBroker:
    def __init__(self) -> None:
        self._channels: dict[UUID, _JobChannel] = {}

    def open(self, job_id: UUID) -> None:
        while len(self._channels) >= EVENT_CHANNEL_LIMIT:
            finished_job_id = next(
                (
                    existing_id
                    for existing_id, channel in self._channels.items()
                    if channel.finished
                ),
                None,
            )
            if finished_job_id is None:
                raise RuntimeError("Too many active job event streams.")
            del self._channels[finished_job_id]
        self._channels[job_id] = _JobChannel()

    def has_channel(self, job_id: UUID) -> bool:
        return job_id in self._channels

    def last_event_id(self, job_id: UUID) -> int | None:
        channel = self._channels.get(job_id)
        return channel.next_id - 1 if channel is not None else None

    async def publish(self, event: JobEvent) -> int:
        channel = self._channels.get(event.job_id)
        if channel is None:
            raise LookupError(f"Event channel for job {event.job_id} is not open.")
        async with channel.condition:
            event_id = channel.next_id
            channel.next_id += 1
            channel.events.append((event_id, event))
            channel.condition.notify_all()
            return event_id

    async def finish(self, job_id: UUID) -> None:
        channel = self._channels.get(job_id)
        if channel is None:
            return
        async with channel.condition:
            channel.finished = True
            channel.condition.notify_all()

    async def next_event(
        self, job_id: UUID, after_event_id: int
    ) -> tuple[int, JobEvent] | None:
        channel = self._channels.get(job_id)
        if channel is None:
            return None
        async with channel.condition:
            await channel.condition.wait_for(
                lambda: any(
                    event_id > after_event_id for event_id, _ in channel.events
                )
                or channel.finished
            )
            for event_id, event in channel.events:
                if event_id > after_event_id:
                    return event_id, event
            return None
