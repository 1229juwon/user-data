"""프로세스 간 수집 작업 잠금.

서버(JobManager)와 사전 수집 스크립트가 서로 다른 프로세스에서 동시에 수집하지 않도록
data/.collection.lock 파일에 OS 수준 배타 잠금을 건다 (CLAUDE.md 6장: 동시 실행 1개).
프로세스가 비정상 종료되면 OS가 잠금을 자동으로 풀어준다.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import IO


class CollectionLock:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._handle: IO[bytes] | None = None

    def try_acquire(self) -> bool:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self._path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        self._handle = handle
        return True

    def release(self) -> None:
        handle = self._handle
        if handle is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            handle.close()
            self._handle = None
