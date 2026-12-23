"""Shared plumbing for the yt-dlp and ffmpeg clients."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

from tubevault.domain.classifier import Evidence, Outcome, OutcomeKind, Tool, classify
from tubevault.domain.errors import ErrorCode

from .job_log import JobLog
from .process import Line, ProcessRunner, RunningProcess, child_environment, run_to_end

OnStart = Callable[[RunningProcess], None]
_KEPT_LINES: Final = 500


class ToolFailed(Exception):
    """A program did not do its job.

    The evidence is kept so the engine can add what it knows, such as a pause request, and
    classify again.
    """

    def __init__(self, evidence: Evidence, outcome: Outcome | None = None) -> None:
        self.evidence = evidence
        self.outcome = outcome or classify(evidence)
        super().__init__(f"{evidence.tool}: {self.outcome.code or self.outcome.kind}")


def _start_failure(tool: Tool, exc: OSError) -> ToolFailed:
    code = ErrorCode.YTDLP_BROKEN if tool is Tool.YTDLP else ErrorCode.FFMPEG_MISSING
    detail = f"{tool} could not be started: {exc.strerror or exc}"
    return ToolFailed(Evidence(tool, 1), Outcome(OutcomeKind.FAILED, code, detail))


def stream(
    runner: ProcessRunner,
    tool: Tool,
    argv: Sequence[str],
    *,
    cwd: Path,
    log: JobLog,
    on_line: Callable[[Line], bool],
    on_start: OnStart | None = None,
) -> Evidence:
    """Run a long command, passing each line on as it arrives.

    on_line returns True for lines it understood. The rest are kept as evidence.
    """
    log.command(argv)
    try:
        process = runner.start(argv, cwd=cwd, env=child_environment())
    except OSError as exc:
        raise _start_failure(tool, exc) from exc
    kept: deque[str] = deque(maxlen=_KEPT_LINES)
    try:
        if on_start:
            on_start(process)
        for line in process.lines():
            log.write(line.text)
            if not on_line(line):
                kept.append(line.text)
        exit_code = process.wait()
    except BaseException:
        process.kill()
        raise
    return Evidence(tool, exit_code, tuple(kept))


def capture(
    runner: ProcessRunner,
    tool: Tool,
    argv: Sequence[str],
    *,
    cwd: Path,
    log: JobLog,
    timeout: float,
    on_start: OnStart | None = None,
) -> tuple[Evidence, list[str]]:
    """Run a short command. Returns the evidence and what it wrote to stdout."""
    log.command(argv)
    try:
        done = run_to_end(runner, argv, cwd=cwd, timeout=timeout, on_start=on_start)
    except TimeoutError as exc:
        # Worded so the classifier files it under NETWORK for yt-dlp.
        message = f"ERROR: {tool} timed out after {timeout:g} seconds"
        log.write(message)
        raise ToolFailed(Evidence(tool, 1, (message,))) from exc
    except OSError as exc:
        raise _start_failure(tool, exc) from exc
    for line in done.lines:
        log.write(line.text)
    return Evidence(tool, done.exit_code, tuple(done.text("stderr"))), done.text("stdout")
