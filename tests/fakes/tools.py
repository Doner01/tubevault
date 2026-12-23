"""An in-memory yt-dlp, ffmpeg, ffprobe and Deno for engine tests.

It reads the real command lines the app builds, creates the files the real programs would, and
runs on the test's own thread. A test can make any step fail, or do something in the middle of it.
"""

from __future__ import annotations

import json
from collections import defaultdict, deque
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from tubevault.infra.process import Line

Step = Literal["version", "playlist", "probe", "download", "measure", "normalize", "inspect"]
Moment = Step | Literal["merge"]
Act = Callable[[], None]

CC = "Creative Commons Attribution license (reuse allowed)"
LOUDNESS = {
    "input_i": "-21.79",
    "input_tp": "-14.45",
    "input_lra": "0.10",
    "input_thresh": "-31.79",
    "normalization_type": "linear",
    "target_offset": "0.01",
}
VERSIONS = {
    "yt-dlp": "2026.12.12",
    "ffmpeg": "ffmpeg version 8.0.1 Copyright (c) the FFmpeg developers",
    "ffprobe": "ffprobe version 8.0.1 Copyright (c) the FFmpeg developers",
    "deno": "deno 2.5.0 (stable, release, x86_64)",
}


def metadata(video_id: str, **changes: object) -> dict[str, Any]:
    return {
        "id": video_id,
        "title": f"Lecture {video_id}",
        "channel": "Example Channel",
        "channel_id": "UC" + "x" * 22,
        "duration": 100,
        "upload_date": "20260115",
        "license": CC,
        "live_status": "not_live",
        "description": "About this video.",
        "formats": [
            {"format_id": "137", "height": 1080, "vcodec": "avc1", "acodec": "none"}
            | {"filesize": 90_000_000},
            {"format_id": "140", "vcodec": "none", "acodec": "mp4a", "filesize": 10_000_000},
        ],
        **changes,
    }


def classify_step(argv: Sequence[str]) -> Step:
    if "--dump-single-json" in argv:
        return "playlist" if "--flat-playlist" in argv else "probe"
    if "--newline" in argv:
        return "download"
    if "-show_streams" in argv:
        return "inspect"
    if "-progress" in argv:
        return "normalize"
    return "measure" if "-af" in argv else "version"


class ScriptedProcess:
    """Runs its script while its output is read. Stopping it ends the script early."""

    def __init__(self, pid: int, script: Iterator[Line], exit_code: int) -> None:
        self.pid = pid
        self.stopped = False
        self._script = script
        self._exit_code = exit_code
        self._captured: list[Line] | None = None

    def _run(self) -> Iterator[Line]:
        while not self.stopped:
            line = next(self._script, None)
            if line is None or self.stopped:
                return
            yield line

    def lines(self) -> Iterator[Line]:
        yield from self._run() if self._captured is None else self._captured

    def wait(self, timeout: float | None = None) -> int:
        if self._captured is None:
            self._captured = list(self._run())
        return 1 if self.stopped else self._exit_code

    def stop(self) -> None:
        self.stopped = True

    def kill(self) -> None:
        self.stopped = True


class FakeTools:
    def __init__(self, bin_dir: Path) -> None:
        self.bin = bin_dir
        self.bin.mkdir(parents=True, exist_ok=True)
        self.installed = {"yt-dlp", "ffmpeg", "ffprobe", "deno"}
        for name in self.installed:
            (self.bin / name).touch()
        self.videos: dict[str, dict[str, Any]] = {}
        self.playlist: dict[str, Any] = {"title": "Course", "entries": []}
        self.calls: list[tuple[Step, list[str]]] = []
        self.failures: dict[Step, deque[tuple[str, ...]]] = defaultdict(deque)
        self._acts: dict[Moment, deque[Act | None]] = defaultdict(deque)
        self.loudness = dict(LOUDNESS)
        self.duration: float = 100
        self.streams = [
            {"codec_type": "video", "codec_name": "h264", "height": 1080},
            {"codec_type": "audio", "codec_name": "aac"},
        ]
        self.silent_about_file = False
        self.resumed_from: list[int] = []
        self._pid = 5000

    def which(self, name: str) -> str | None:
        return str(self.bin / name) if name in self.installed else None

    def fail(self, step: Step, *errors: str, times: int = 1) -> None:
        self.failures[step].extend([errors or ("ERROR: something odd",)] * times)

    def during(self, moment: Moment, act: Act, *, run: int = 1) -> None:
        """Do something once, in the middle of a step. run=2 means the second time it runs."""
        self._acts[moment].extend([*[None] * (run - 1), act])

    def _act(self, moment: Moment) -> Iterator[Line]:
        act = self._acts[moment].popleft() if self._acts[moment] else None
        if act is not None:
            act()
            yield Line("stderr", "still working")

    def steps(self) -> list[Step]:
        return [step for step, _ in self.calls if step != "version"]

    def start(self, argv: Sequence[str], *, cwd: Path, env: Mapping[str, str]) -> ScriptedProcess:
        assert "SIM_API_KEY" not in env
        step = classify_step(argv)
        self.calls.append((step, list(argv)))
        self._pid += 1
        failure = self.failures[step].popleft() if self.failures[step] else None
        script = self._script(step, list(argv), failure)
        return ScriptedProcess(self._pid, script, 1 if failure is not None else 0)

    def _script(
        self, step: Step, argv: list[str], failure: tuple[str, ...] | None
    ) -> Iterator[Line]:
        body: dict[Step, Callable[[list[str]], Iterator[Line]]] = {
            "version": self._version,
            "playlist": self._playlist,
            "probe": self._probe,
            "download": self._download,
            "measure": self._measure,
            "normalize": self._normalize,
            "inspect": self._inspect,
        }
        lines = body[step](argv)
        if step in ("download", "normalize"):
            yield next(lines)  # Both leave a partial file behind before anything goes wrong.
        yield from self._act(step)
        if failure is not None:
            yield from (Line("stderr", text) for text in failure)
            return
        yield from lines

    def _version(self, argv: list[str]) -> Iterator[Line]:
        yield Line("stdout", VERSIONS[Path(argv[0]).name])

    def _playlist(self, _argv: list[str]) -> Iterator[Line]:
        yield Line("stdout", json.dumps(self.playlist))

    def _probe(self, argv: list[str]) -> Iterator[Line]:
        video_id = argv[-1].partition("v=")[2]
        yield Line("stdout", json.dumps(self.videos.get(video_id) or metadata(video_id)))

    def _download(self, argv: list[str]) -> Iterator[Line]:
        video_id = argv[-1].partition("v=")[2]
        home = Path(next(a for a in argv if a.startswith("home:")).removeprefix("home:"))
        flag = "--audio-format" if "--audio-format" in argv else "--merge-output-format"
        extension = argv[argv.index(flag) + 1]
        part = home / "tmp" / f"{video_id}.f137.mp4.part"
        part.parent.mkdir(exist_ok=True)
        self.resumed_from.append(part.stat().st_size if part.exists() else 0)
        with part.open("ab") as handle:
            handle.write(b"half of it.")
        formats = [
            {"format_id": "137", "filesize": 90_000_000, "height": 1080},
            {"format_id": "140", "filesize": 10_000_000},
        ]
        yield Line("stdout", f"@@FMTS@@{json.dumps(formats)}")
        done = {"status": "finished", "downloaded_bytes": 90_000_000, "total_bytes": 90_000_000}
        yield Line("stdout", f'@@PROG@@{json.dumps(done)}|"137"')
        yield Line("stderr", '@@POST@@{"status": "started", "postprocessor": "Merger"}')
        yield from self._act("merge")
        part.unlink()
        media = home / f"{video_id}.{extension}"
        media.write_bytes(f"media {video_id}".encode())
        if not self.silent_about_file:
            yield Line("stdout", f"@@FILE@@{json.dumps(str(media))}")

    def _measure(self, _argv: list[str]) -> Iterator[Line]:
        yield Line("stderr", json.dumps(self.loudness))

    def _normalize(self, argv: list[str]) -> Iterator[Line]:
        source, output = Path(argv[argv.index("-i") + 1]), Path(argv[-1])
        output.write_bytes(b"half")
        yield Line("stdout", "out_time_us=50000000")
        output.write_bytes(source.read_bytes() + b" normalized")
        yield Line("stderr", json.dumps(self.loudness))

    def _inspect(self, _argv: list[str]) -> Iterator[Line]:
        yield Line(
            "stdout",
            json.dumps({"streams": self.streams, "format": {"duration": str(self.duration)}}),
        )
