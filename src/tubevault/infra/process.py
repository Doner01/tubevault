"""Starts external programs, reads their output safely and stops them completely."""

from __future__ import annotations

import os
import queue
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Final, Literal, Protocol

import psutil

SECRET_VARIABLES: Final = frozenset({"SIM_API_KEY"})
_POLL_S: Final = 0.05
_DRAIN_S: Final = 2.0
_SAME_START_S: Final = 1.0


@dataclass(frozen=True)
class Line:
    stream: Literal["stdout", "stderr"]
    text: str


class RunningProcess(Protocol):
    """A started program. wait() raises TimeoutError if the program is still running."""

    pid: int

    def lines(self) -> Iterator[Line]: ...
    def stop(self) -> None: ...
    def kill(self) -> None: ...
    def wait(self, timeout: float | None = None) -> int: ...


class ProcessRunner(Protocol):
    def start(
        self, argv: Sequence[str], *, cwd: Path, env: Mapping[str, str]
    ) -> RunningProcess: ...


@dataclass(frozen=True)
class StopTimeouts:
    """How long to wait after each signal before trying a stronger one, in seconds."""

    interrupt: float = 8
    terminate: float = 3
    kill: float = 5


@dataclass(frozen=True)
class Completed:
    exit_code: int
    lines: tuple[Line, ...]

    def text(self, stream: Literal["stdout", "stderr"]) -> list[str]:
        return [line.text for line in self.lines if line.stream == stream]


def child_environment(base: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment for a child process, without any secret."""
    source = os.environ if base is None else base
    return {key: value for key, value in source.items() if key.upper() not in SECRET_VARIABLES}


def run_to_end(
    runner: ProcessRunner,
    argv: Sequence[str],
    *,
    cwd: Path,
    timeout: float,
    on_start: Callable[[RunningProcess], None] | None = None,
) -> Completed:
    """Run a short command and collect its output, or kill it and raise TimeoutError."""
    process = runner.start(argv, cwd=cwd, env=child_environment())
    try:
        if on_start:
            on_start(process)
        exit_code = process.wait(timeout)
    except BaseException:
        process.kill()
        raise
    return Completed(exit_code, tuple(process.lines()))


class SubprocessRunner:
    def __init__(self, timeouts: StopTimeouts | None = None) -> None:
        self._timeouts = timeouts or StopTimeouts()

    def start(self, argv: Sequence[str], *, cwd: Path, env: Mapping[str, str]) -> RunningProcess:
        """Start a program without a shell or a console window. Raises OSError if it cannot run."""
        safe_env = child_environment(env)
        if sys.platform == "win32":
            process = subprocess.Popen(
                list(argv),
                cwd=cwd,
                env=safe_env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        else:
            process = subprocess.Popen(
                list(argv),
                cwd=cwd,
                env=safe_env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
            )
        return _ChildProcess(process, self._timeouts)


class _ChildProcess:
    def __init__(self, process: subprocess.Popen[bytes], timeouts: StopTimeouts) -> None:
        assert process.stdout is not None
        assert process.stderr is not None
        self.pid = process.pid
        self._process = process
        self._timeouts = timeouts
        self._stop_lock = threading.Lock()
        # Unbounded, so a child can always finish writing even if nobody is reading yet.
        self._queue: queue.SimpleQueue[Line | None] = queue.SimpleQueue()
        self._open_streams = 2
        self._start_reader("stdout", process.stdout)
        self._start_reader("stderr", process.stderr)

    def lines(self) -> Iterator[Line]:
        """Yield output from both streams until the program ends. Meant for one consumer."""
        give_up_at: float | None = None
        while self._open_streams:
            try:
                item = self._queue.get(timeout=_POLL_S)
            except queue.Empty:
                # A leftover grandchild can hold the pipes open after the program has ended.
                if self._process.poll() is not None:
                    give_up_at = give_up_at or time.monotonic() + _DRAIN_S
                    if time.monotonic() >= give_up_at:
                        return
                continue
            give_up_at = None
            if item is None:
                self._open_streams -= 1
            else:
                yield item

    def wait(self, timeout: float | None = None) -> int:
        try:
            return self._process.wait(timeout)
        except subprocess.TimeoutExpired:
            raise TimeoutError(f"process {self.pid} is still running") from None

    def stop(self) -> None:
        """Stop the program and everything it started, giving it time to save partial files."""
        self._end(gentle=True)

    def kill(self) -> None:
        """Stop the program and everything it started at once."""
        self._end(gentle=False)

    def _end(self, *, gentle: bool) -> None:
        with self._stop_lock:
            if sys.platform == "win32":
                if self._process.poll() is None:
                    terminate_tree(self.pid, self._timeouts.kill)
            else:
                self._signal_group(gentle=gentle)
            self.wait(self._timeouts.kill)

    if sys.platform != "win32":

        def _signal_group(self, *, gentle: bool) -> None:
            """The program leads its own process group, so one signal reaches all of it."""
            steps = [(signal.SIGKILL, self._timeouts.kill)]
            if gentle:
                steps = [
                    (signal.SIGINT, self._timeouts.interrupt),
                    (signal.SIGTERM, self._timeouts.terminate),
                    *steps,
                ]
            for signum, patience in steps:
                if not self._group_alive():
                    return
                with suppress(ProcessLookupError, PermissionError):
                    os.killpg(self.pid, signum)
                deadline = time.monotonic() + patience
                while time.monotonic() < deadline:
                    if not self._group_alive():
                        return
                    time.sleep(_POLL_S)

        def _group_alive(self) -> bool:
            self._process.poll()  # Reap the leader, or it would linger as a zombie.
            for pid in psutil.pids():
                with suppress(ProcessLookupError, PermissionError, psutil.NoSuchProcess):
                    if os.getpgid(pid) == self.pid and _is_live(psutil.Process(pid)):
                        return True
            return False

    def _start_reader(self, stream: Literal["stdout", "stderr"], pipe: IO[bytes]) -> None:
        def read() -> None:
            try:
                with pipe:
                    for raw in pipe:
                        text = raw.decode("utf-8", "replace").rstrip("\r\n")
                        self._queue.put(Line(stream, text))
            finally:
                self._queue.put(None)

        threading.Thread(target=read, name=f"{stream}-{self.pid}", daemon=True).start()


def process_started_at(pid: int) -> float | None:
    """When a process was created, or None if it is gone. Together with the PID this is unique."""
    try:
        return psutil.Process(pid).create_time()
    except psutil.Error:
        return None


def stop_orphan(pid: int, started_at: float, timeouts: StopTimeouts | None = None) -> bool:
    """Stop a process left behind by a crash. Does nothing if the PID now belongs to another."""
    timeouts = timeouts or StopTimeouts()
    found = process_started_at(pid)
    if found is None or abs(found - started_at) > _SAME_START_S:
        return False
    if sys.platform != "win32":
        # Give yt-dlp the chance to save its partial file, as in a normal stop.
        with suppress(ProcessLookupError, PermissionError):
            os.kill(pid, signal.SIGINT)
        deadline = time.monotonic() + timeouts.interrupt
        with suppress(psutil.NoSuchProcess):
            process = psutil.Process(pid)
            while _is_live(process) and time.monotonic() < deadline:
                time.sleep(_POLL_S)
    terminate_tree(pid, timeouts.kill)
    return True


def _is_live(process: psutil.Process) -> bool:
    """A zombie has already ended and is only waiting for its parent to notice."""
    try:
        return process.status() not in (psutil.STATUS_ZOMBIE, psutil.STATUS_DEAD)
    except psutil.NoSuchProcess:
        return False
    except psutil.AccessDenied:
        return True


def terminate_tree(pid: int, timeout: float) -> None:
    """End a process and its descendants, children first. This is how Windows stops a job."""
    try:
        parent = psutil.Process(pid)
        for _ in range(3):  # A child may start another one while this is running.
            children = [p for p in parent.children(recursive=True) if _is_live(p)]
            if not children:
                break
            _terminate(children[::-1], timeout)
        _terminate([parent], timeout)
    except psutil.NoSuchProcess:
        return


def _terminate(processes: Sequence[psutil.Process], timeout: float) -> None:
    for process in processes:
        # Windows reports AccessDenied for a process that is already closing.
        with suppress(psutil.NoSuchProcess, psutil.AccessDenied):
            process.kill()
    deadline = time.monotonic() + timeout
    while any(_is_live(p) for p in processes) and time.monotonic() < deadline:
        time.sleep(_POLL_S)
