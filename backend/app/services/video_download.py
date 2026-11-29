"""수집한 영상의 파일을 yt-dlp로 내려받는 서비스.

- 항목 상세에서 사용자가 버튼을 눌렀을 때만 실행한다(수집 흐름과 분리).
- yt-dlp는 별도 프로세스(`python -m yt_dlp`)로 실행하고, 스레드에서 기다린다.
  Windows에서 asyncio 하위 프로세스 API가 이벤트 루프 종류에 따라 동작하지 않을 수 있어서다.
- 동시 다운로드는 1건이다. 로그인, 쿠키, 프록시 같은 차단 회피 옵션은 쓰지 않는다.
- ffmpeg가 있으면 영상·음성 스트림을 받아 mp4로 합친다. 없으면 영상·음성이 한 파일에 든
  포맷만 시도한다(YouTube가 이런 포맷을 주지 않는 영상이 많아 실패할 수 있다).
  ffmpeg 탐색 순서: FFMPEG_PATH 환경변수 → PATH의 ffmpeg → imageio-ffmpeg 패키지.
- 다운로드 기록(시점, 파일, 크기, 포맷)은 `data/videos/{video_id}.download.json`에 남긴다.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from app.db import PROJECT_ROOT
from app.schemas import SourceType, utc_now

VIDEO_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{11}$")
# ffmpeg 없음: 영상+음성이 한 파일에 든 포맷만.
SINGLE_FILE_FORMAT = (
    "best[height<=720][ext=mp4][vcodec!=none][acodec!=none]/"
    "best[height<=720][vcodec!=none][acodec!=none]"
)
# ffmpeg 있음: 720p 이하 영상 + 음성을 받아 mp4로 병합.
# 브라우저 재생 호환을 위해 H.264(avc1) 영상을 먼저 고른다.
MERGE_FORMAT = (
    "bv*[height<=720][vcodec^=avc1]+ba[ext=m4a]/"
    "bv*[height<=720][ext=mp4]+ba[ext=m4a]/bv*[height<=720]+ba/"
    "b[height<=720]"
)
MAX_FILESIZE = "500M"
DOWNLOAD_TIMEOUT_SEC = 15 * 60
MEDIA_SUFFIXES = {".mp4", ".webm", ".mkv", ".3gp", ".mov"}

Runner = Callable[[list[str], float], "subprocess.CompletedProcess[str]"]


def _default_runner(command: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env={**os.environ, "PYTHONUTF8": "1"},
    )


class VideoDownloadBusyError(Exception):
    pass


class InvalidVideoIdError(ValueError):
    pass


@dataclass
class VideoDownloadStatus:
    video_id: str
    status: str  # none | downloading | done | error
    file_name: str | None = None
    file_size: int | None = None
    format_id: str | None = None
    started_at: str | None = None
    downloaded_at: str | None = None
    elapsed_sec: float | None = None
    error_message: str | None = None
    # 화면 버튼으로 받는 파일은 그 시점에 네트워크로 받으므로 항상 live다.
    source_type: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class VideoDownloader:
    def __init__(
        self,
        *,
        project_root: Path = PROJECT_ROOT,
        runner: Runner = _default_runner,
        python_executable: str = sys.executable,
        timeout_sec: float = DOWNLOAD_TIMEOUT_SEC,
        ffmpeg_path: str | None | bool = True,
    ) -> None:
        # ffmpeg_path=True: 자동 탐색, None/False: 사용 안 함, 문자열: 그 경로 사용.
        self.ffmpeg_path = find_ffmpeg() if ffmpeg_path is True else (ffmpeg_path or None)
        self.videos_dir = project_root / "data" / "videos"
        self._runner = runner
        self._python = python_executable
        self._timeout = timeout_sec
        self._active: dict[str, VideoDownloadStatus] = {}
        self._errors: dict[str, VideoDownloadStatus] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._started: dict[str, float] = {}
        self._lock = asyncio.Lock()

    @staticmethod
    def _check_id(video_id: str) -> None:
        if not VIDEO_ID_PATTERN.fullmatch(video_id):
            raise InvalidVideoIdError("video_id 형식이 올바르지 않습니다.")

    def _record_path(self, video_id: str) -> Path:
        return self.videos_dir / f"{video_id}.download.json"

    def media_path(self, video_id: str) -> Path | None:
        self._check_id(video_id)
        record = self._read_record(video_id)
        if record is None or not record.file_name:
            return None
        path = self.videos_dir / record.file_name
        return path if path.is_file() else None

    def _read_record(self, video_id: str) -> VideoDownloadStatus | None:
        path = self._record_path(video_id)
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return VideoDownloadStatus(**data)
        except (OSError, ValueError, TypeError):
            return None

    def status(self, video_id: str) -> VideoDownloadStatus:
        self._check_id(video_id)
        if video_id in self._active:
            active = self._active[video_id]
            return VideoDownloadStatus(
                **{
                    **active.to_dict(),
                    "elapsed_sec": round(time.perf_counter() - self._started[video_id], 1),
                }
            )
        record = self._read_record(video_id)
        if record is not None and self.media_path(video_id) is not None:
            return record
        if video_id in self._errors:
            return self._errors[video_id]
        return VideoDownloadStatus(video_id=video_id, status="none")

    async def start(self, video_id: str) -> VideoDownloadStatus:
        self._check_id(video_id)
        async with self._lock:
            if video_id in self._active:
                return self.status(video_id)
            if self._active:
                raise VideoDownloadBusyError("다른 영상을 내려받는 중입니다. 끝난 뒤 다시 시도하세요.")
            existing = self.status(video_id)
            if existing.status == "done":
                return existing
            self._errors.pop(video_id, None)
            self._started[video_id] = time.perf_counter()
            self._active[video_id] = VideoDownloadStatus(
                video_id=video_id,
                status="downloading",
                source_type=SourceType.LIVE.value,
                started_at=utc_now().isoformat(),
            )
            self._tasks[video_id] = asyncio.create_task(self._run(video_id))
        return self.status(video_id)

    async def wait(self, video_id: str) -> None:
        task = self._tasks.get(video_id)
        if task is not None:
            await task

    async def shutdown(self) -> None:
        for task in list(self._tasks.values()):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks.values(), return_exceptions=True)

    def _command(self, video_id: str) -> list[str]:
        command = [
            self._python,
            "-m",
            "yt_dlp",
            # 사용자 설정 파일(쿠키·프록시 등)이 끼어들지 않게 한다.
            "--ignore-config",
            "--no-playlist",
            "--no-progress",
            "--no-mtime",
            "--restrict-filenames",
        ]
        if self.ffmpeg_path:
            command += [
                f"--format={MERGE_FORMAT}",
                "--merge-output-format=mp4",
                f"--ffmpeg-location={self.ffmpeg_path}",
            ]
        else:
            command.append(f"--format={SINGLE_FILE_FORMAT}")
        return command + [
            f"--max-filesize={MAX_FILESIZE}",
            f"--output={self.videos_dir / (video_id + '.%(ext)s')}",
            "--print=after_move:%(format_id)s\t%(filepath)s",
            "--",
            f"https://www.youtube.com/watch?v={video_id}",
        ]

    async def _run(self, video_id: str) -> None:
        active = self._active[video_id]
        try:
            self.videos_dir.mkdir(parents=True, exist_ok=True)
            try:
                result = await asyncio.to_thread(
                    self._runner, self._command(video_id), self._timeout
                )
            except subprocess.TimeoutExpired:
                raise RuntimeError(f"다운로드가 {int(self._timeout)}초 안에 끝나지 않아 중단했습니다.")
            except OSError as error:
                raise RuntimeError(f"yt-dlp를 실행하지 못했습니다: {error}")

            if result.returncode != 0:
                message = _last_error_line(result.stderr) or f"yt-dlp 종료 코드 {result.returncode}"
                if not self.ffmpeg_path and "format is not available" in message:
                    message += (
                        " — 이 영상은 영상·음성이 분리된 포맷만 제공합니다. ffmpeg를 설치하면"
                        " 받을 수 있습니다(FFMPEG_PATH 또는 PATH, 또는 pip install imageio-ffmpeg)."
                    )
                raise RuntimeError(message)

            format_id, file_path = _parse_print(result.stdout)
            path = Path(file_path) if file_path else None
            if path is None or not path.is_file() or path.parent.resolve() != self.videos_dir.resolve():
                raise RuntimeError(
                    "yt-dlp가 파일을 만들지 않았습니다. 단일 파일 포맷이 없거나 파일 크기 상한"
                    f"({MAX_FILESIZE})을 넘었을 수 있습니다."
                )
            if path.suffix.lower() not in MEDIA_SUFFIXES:
                raise RuntimeError(f"예상하지 않은 파일 형식입니다: {path.suffix}")

            record = VideoDownloadStatus(
                video_id=video_id,
                status="done",
                source_type=SourceType.LIVE.value,
                file_name=path.name,
                file_size=path.stat().st_size,
                format_id=format_id,
                started_at=active.started_at,
                downloaded_at=utc_now().isoformat(),
                elapsed_sec=round(time.perf_counter() - self._started[video_id], 1),
            )
            self._record_path(video_id).write_text(
                json.dumps(record.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception as error:  # noqa: BLE001 - 실패 내용은 화면에 그대로 보여준다.
            self._errors[video_id] = VideoDownloadStatus(
                video_id=video_id,
                status="error",
                source_type=SourceType.LIVE.value,
                started_at=active.started_at,
                elapsed_sec=round(time.perf_counter() - self._started[video_id], 1),
                error_message=str(error),
            )
        finally:
            self._active.pop(video_id, None)
            self._tasks.pop(video_id, None)


def find_ffmpeg() -> str | None:
    configured = os.getenv("FFMPEG_PATH", "").strip()
    if configured and Path(configured).is_file():
        return configured
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg  # type: ignore[import-not-found]

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001 - 패키지가 없거나 바이너리를 못 찾으면 ffmpeg 없음으로 본다.
        return None


def _parse_print(stdout: str) -> tuple[str | None, str | None]:
    for line in reversed(stdout.splitlines()):
        if "\t" in line:
            format_id, _, file_path = line.partition("\t")
            return (format_id.strip() or None), (file_path.strip() or None)
    return None, None


def _last_error_line(stderr: str) -> str | None:
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    for line in reversed(lines):
        if line.startswith("ERROR"):
            return line[:500]
    return lines[-1][:500] if lines else None
