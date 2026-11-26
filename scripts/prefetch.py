"""사전 수집(prefetched) 실행 스크립트.

실제 YouTube 수집기를 그대로 실행하되, 작업과 항목을 처음부터 source_type=prefetched로 저장한다.
수집한 값을 손으로 만들거나 고치거나 복제하지 않는다 (CLAUDE.md 3장).
이미 live로 저장된 작업의 라벨을 바꾸는 기능은 없다.

사용 예 (프로젝트 루트에서):
  .\.venv\Scripts\python.exe scripts\prefetch.py --query "검색어" --max-items 20 --methods both
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.schemas import CollectionMethod, CreateJobRequest, SourceType  # noqa: E402
from app.services.jobs import JobConflictError, JobManager  # noqa: E402
from app.storage import get_job, list_items  # noqa: E402


async def run(query: str, max_items: int, methods: str) -> int:
    manager = JobManager()
    try:
        job = await manager.submit(
            CreateJobRequest(query=query, max_items=max_items, methods=CollectionMethod(methods)),
            source_type=SourceType.PREFETCHED,
        )
    except JobConflictError as error:
        print(f"사전 수집을 시작하지 않았습니다: {error}", flush=True)
        return 2
    print(f"작업 시작: {job.id} (수집 조건: {job.query}, 방식: {methods}, 상한: {max_items})", flush=True)

    cursor = 0
    while True:
        next_event = await manager.events.next_event(job.id, cursor)
        if next_event is None:
            break
        cursor, event = next_event
        if event.event.value == "progress":
            d = event.data
            print(f"  진행 {d['collected']}/{d['target']} 성공 {d['ok']} 오류 {d['error']} ({d['elapsed_sec']:.1f}초)", flush=True)
        elif event.event.value in {"method_switched", "job_failed", "job_finished"}:
            print(f"  {event.event.value}: {event.data}", flush=True)

    await manager.wait_for_job(job.id)
    stored = get_job(job.id)
    items = list_items(job.id)
    assert stored is not None
    ok = sum(1 for item in items if item.status.value == "ok")
    print(
        f"결과: 상태 {stored.status.value}, 레코드 {len(items)}건 (성공 {ok} / 오류 {len(items) - ok}), "
        f"API 쿼터 {stored.api_quota_used}단위, source_type={stored.source_type.value}",
        flush=True,
    )
    return 0 if stored.status.value == "done" else 1


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="사전 수집(prefetched) 실행")
    parser.add_argument("--query", required=True)
    parser.add_argument("--max-items", type=int, default=20)
    parser.add_argument("--methods", choices=["api", "crawl", "both"], default="both")
    args = parser.parse_args()
    return asyncio.run(run(args.query, args.max_items, args.methods))


if __name__ == "__main__":
    raise SystemExit(main())
