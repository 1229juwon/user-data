"""크롤링 워커 프로세스 실행기.

Windows에서 Uvicorn 이벤트 루프와 Playwright 하위 프로세스가 충돌하지 않도록
크롤러는 별도 프로세스(workers/crawl_worker.py)로 실행하고, 표준 출력의
JSON Lines를 스레드에서 읽어 비동기로 전달한다. asyncio 하위 프로세스 API는
이벤트 루프 종류에 따라 Windows에서 동작하지 않을 수 있으므로 사용하지 않는다.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from app.db import PROJECT_ROOT

WORKER_PATH = PROJECT_ROOT / "backend" / "workers" / "crawl_worker.py"
CRAWL_PAGE_LIMIT = 20
CRAWL_INTERVAL_SEC = 3.0


class CrawlWorkerError(Exception):
    pass


class CrawlProcess:
    def __init__(
        self,
        *,
        query: str,
        max_items: int,
        captures_dir: Path,
        capture_prefix: str,
        video_ids: list[str] | None = None,
        page_limit: int = CRAWL_PAGE_LIMIT,
        interval_sec: float = CRAWL_INTERVAL_SEC,
        worker_path: Path = WORKER_PATH,
        python_executable: str = sys.executable,
    ) -> None:
        # 값은 반드시 "--옵션=값" 형식으로 넘긴다. video_id와 검색어는 '-'로 시작할 수 있어
        # "--옵션 값" 형식이면 argparse가 값을 옵션으로 오인한다.
        self._command = [
            python_executable,
            str(worker_path),
            f"--query={query}",
            f"--max-items={max_items}",
            f"--page-limit={page_limit}",
            f"--interval={interval_sec}",
            f"--captures-dir={captures_dir}",
            f"--capture-prefix={capture_prefix}",
        ]
        if video_ids:
            self._command.append(f"--video-ids={','.join(video_ids)}")
        self._process: subprocess.Popen[str] | None = None

    async def messages(self) -> AsyncIterator[dict[str, Any]]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        environment = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            self._process = subprocess.Popen(
                self._command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=environment,
                creationflags=creation_flags,
            )
        except OSError as error:
            raise CrawlWorkerError(f"크롤링 워커를 시작하지 못했습니다: {error}") from error

        process = self._process
        stderr_tail: list[str] = []

        def read_stdout() -> None:
            assert process.stdout is not None
            for line in process.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if isinstance(message, dict):
                    loop.call_soon_threadsafe(queue.put_nowait, message)
            loop.call_soon_threadsafe(queue.put_nowait, None)

        def read_stderr() -> None:
            assert process.stderr is not None
            for line in process.stderr:
                stderr_tail.append(line.rstrip())
                del stderr_tail[:-20]

        threading.Thread(target=read_stdout, daemon=True).start()
        threading.Thread(target=read_stderr, daemon=True).start()

        finished = False
        try:
            while True:
                message = await queue.get()
                if message is None:
                    break
                yield message
                if message.get("type") in {"done", "fatal"}:
                    finished = True
            return_code = await asyncio.to_thread(process.wait)
            if not finished:
                detail = stderr_tail[-1] if stderr_tail else f"종료 코드 {return_code}"
                raise CrawlWorkerError(f"크롤링 워커가 결과 없이 종료되었습니다: {detail}")
        finally:
            self.terminate()

    def terminate(self) -> None:
        process = self._process
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
