"""yt-dlp download service tests. The yt-dlp process is replaced by a fixture runner."""

import asyncio
import json
import subprocess

import pytest

from app.services.video_download import (
    InvalidVideoIdError,
    VideoDownloadBusyError,
    VideoDownloader,
)

VIDEO_ID = "abcDEF12345"


def make_runner(tmp_path, *, returncode=0, write_file=True, stderr="", calls=None, gate=None):
    def runner(command, timeout):
        if calls is not None:
            calls.append(command)
        if gate is not None:
            gate.wait(5)
        path = tmp_path / "data" / "videos" / f"{VIDEO_ID}.mp4"
        if write_file and returncode == 0:
            path.write_bytes(b"fixture-video")
        stdout = f"18\t{path}\n" if write_file else ""
        return subprocess.CompletedProcess(command, returncode, stdout, stderr)

    return runner


def test_download_success_writes_record(tmp_path) -> None:
    async def run() -> None:
        calls: list[list[str]] = []
        downloader = VideoDownloader(project_root=tmp_path, ffmpeg_path=None, runner=make_runner(tmp_path, calls=calls))
        assert downloader.status(VIDEO_ID).status == "none"
        started = await downloader.start(VIDEO_ID)
        assert started.status == "downloading"
        await downloader.wait(VIDEO_ID)

        status = downloader.status(VIDEO_ID)
        assert status.status == "done"
        assert status.file_name == f"{VIDEO_ID}.mp4"
        assert status.file_size == len(b"fixture-video")
        assert status.format_id == "18"
        assert status.source_type == "live"
        assert downloader.media_path(VIDEO_ID) is not None
        record = json.loads(
            (tmp_path / "data" / "videos" / f"{VIDEO_ID}.download.json").read_text(encoding="utf-8")
        )
        assert record["status"] == "done"

        command = calls[0]
        assert command[-2:] == ["--", f"https://www.youtube.com/watch?v={VIDEO_ID}"]
        assert not any("cookie" in part or "proxy" in part for part in command)

        # Already downloaded: no second yt-dlp run.
        assert (await downloader.start(VIDEO_ID)).status == "done"
        assert len(calls) == 1

    asyncio.run(run())


def test_download_failure_is_reported(tmp_path) -> None:
    async def run() -> None:
        downloader = VideoDownloader(
            project_root=tmp_path,
            ffmpeg_path=None,
            runner=make_runner(
                tmp_path, returncode=1, write_file=False, stderr="WARNING: x\nERROR: fixture failure\n"
            ),
        )
        await downloader.start(VIDEO_ID)
        await downloader.wait(VIDEO_ID)
        status = downloader.status(VIDEO_ID)
        assert status.status == "error"
        assert status.error_message == "ERROR: fixture failure"
        assert downloader.media_path(VIDEO_ID) is None

    asyncio.run(run())


def test_missing_output_file_is_error(tmp_path) -> None:
    async def run() -> None:
        downloader = VideoDownloader(
            project_root=tmp_path, ffmpeg_path=None, runner=make_runner(tmp_path, write_file=False)
        )
        await downloader.start(VIDEO_ID)
        await downloader.wait(VIDEO_ID)
        assert downloader.status(VIDEO_ID).status == "error"

    asyncio.run(run())


def test_only_one_download_at_a_time(tmp_path) -> None:
    import threading

    async def run() -> None:
        gate = threading.Event()
        downloader = VideoDownloader(project_root=tmp_path, ffmpeg_path=None, runner=make_runner(tmp_path, gate=gate))
        await downloader.start(VIDEO_ID)
        with pytest.raises(VideoDownloadBusyError):
            await downloader.start("zzzzzzzzzzz")
        gate.set()
        await downloader.wait(VIDEO_ID)

    asyncio.run(run())


def test_invalid_video_id_rejected(tmp_path) -> None:
    downloader = VideoDownloader(project_root=tmp_path)
    for bad in ["fixture-a", "../../etc/pw", "-abcdefghij"[:11] + "x"]:
        with pytest.raises(InvalidVideoIdError):
            downloader.status(bad)


def test_command_uses_merge_when_ffmpeg_available(tmp_path) -> None:
    with_ffmpeg = VideoDownloader(project_root=tmp_path, ffmpeg_path="C:/fixture/ffmpeg.exe")
    command = with_ffmpeg._command(VIDEO_ID)
    assert "--merge-output-format=mp4" in command
    assert "--ffmpeg-location=C:/fixture/ffmpeg.exe" in command

    without = VideoDownloader(project_root=tmp_path, ffmpeg_path=None)
    single = next(p for p in without._command(VIDEO_ID) if p.startswith("--format="))
    assert all("height<=720" in option for option in single.removeprefix("--format=").split("/"))
    assert not any(part.startswith("--ffmpeg-location") for part in without._command(VIDEO_ID))


def test_unavailable_format_without_ffmpeg_explains_cause(tmp_path) -> None:
    async def run() -> None:
        downloader = VideoDownloader(
            project_root=tmp_path,
            ffmpeg_path=None,
            runner=make_runner(
                tmp_path,
                returncode=1,
                write_file=False,
                stderr="ERROR: [youtube] x: Requested format is not available.\n",
            ),
        )
        await downloader.start(VIDEO_ID)
        await downloader.wait(VIDEO_ID)
        assert "ffmpeg" in (downloader.status(VIDEO_ID).error_message or "")

    asyncio.run(run())
