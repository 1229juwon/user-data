from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI

from app.api.items import router as items_router
from app.api.jobs import router as jobs_router
from app.services.jobs import JobManager


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    manager = JobManager()
    application.state.job_manager = manager
    try:
        yield
    finally:
        await manager.shutdown()


app = FastAPI(title="YouTube 정보 수집", lifespan=lifespan)
app.include_router(jobs_router)
app.include_router(items_router)


@app.get("/api/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}
