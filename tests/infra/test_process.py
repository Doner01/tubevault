from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import psutil
import pytest

from fakes.runner import FakeProcess, FakeRunner, out
from tubevault.infra.process import (
    Completed,
    Line,
    RunningProcess,
    StopTimeouts,
    SubprocessRunner,
    child_environment,
    run_to_end,
    terminate_tree,
)

FAKE = str(Path(__file__).parents[1] / "fakes" / "fake_ytdlp.py")
Start = Callable[..., RunningProcess]


def alive(pid: int) -> bool:
    try:
        return psutil.Process(pid).status() not in (psutil.STATUS_ZOMBIE, psutil.STATUS_DEAD)
    except psutil.NoSuchProcess:
        return False


def wait_until_gone(pids: list[int]) -> bool:
    deadline = time.monotonic() + 5
    while any(alive(pid) for pid in pids):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.02)
    return True


def read_pids(process: RunningProcess) -> list[int]:
    """The program and its child each print their own PID once they are ready."""
    lines = process.lines()
    return [int(next(lines).text) for _ in range(2)]


@pytest.fixture
def start(tmp_path: Path) -> Iterator[Start]:
    runner = SubprocessRunner(StopTimeouts(interrupt=0.4, terminate=0.4, kill=5))
    started: list[RunningProcess] = []

    def begin(*arguments: str) -> RunningProcess:
        argv = [sys.executable, FAKE, *arguments]
        process = runner.start(argv, cwd=tmp_path, env=child_environment())
        started.append(process)
        return process

    yield begin
    for process in started:
        process.kill()


def test_t07_a_flood_on_stderr_does_not_deadlock(start: Start) -> None:
    process = start("flood")
    collected: list[Line] = []
    reader = threading.Thread(target=lambda: collected.extend(process.lines()), daemon=True)
    reader.start()
    reader.join(timeout=20)
    assert not reader.is_alive()
    assert [line.text for line in collected if line.stream == "stdout"] == ["start", "end"]
    stderr_size = sum(len(line.text) + 1 for line in collected if line.stream == "stderr")
    assert stderr_size == 1_000_000
    assert process.wait(5) == 0


def test_t07_the_program_can_finish_before_anyone_reads(start: Start) -> None:
    process = start("flood")
    assert process.wait(20) == 0
    assert len(list(process.lines())) == 10_002


def test_t08_stop_ends_the_child_and_its_grandchild(start: Start, tmp_path: Path) -> None:
    signals = tmp_path / "signals"
    process = start("polite", str(signals))
    pids = read_pids(process)
    assert all(alive(pid) for pid in pids)
    process.stop()
    assert wait_until_gone(pids)
    if sys.platform != "win32":
        assert signals.read_text().split() == ["SIGINT"]


@pytest.mark.parametrize(
    ("mode", "expected"),
    [("ignores_sigint", ["SIGINT", "SIGTERM"]), ("ignores_all", ["SIGINT", "SIGTERM"])],
)
def test_t09_a_stubborn_child_is_escalated(
    start: Start, tmp_path: Path, mode: str, expected: list[str]
) -> None:
    signals = tmp_path / "signals"
    process = start(mode, str(signals))
    pids = read_pids(process)
    process.stop()
    assert wait_until_gone(pids)
    if sys.platform != "win32":
        assert signals.read_text().split() == expected


def test_t09_a_grandchild_that_outlives_its_parent_is_also_stopped(
    start: Start, tmp_path: Path
) -> None:
    process = start("stubborn_grandchild", str(tmp_path / "signals"))
    pids = read_pids(process)
    process.stop()
    assert wait_until_gone(pids)


def test_stop_and_kill_can_be_repeated(start: Start, tmp_path: Path) -> None:
    process = start("polite", str(tmp_path / "signals"))
    pids = read_pids(process)
    process.kill()
    process.kill()
    process.stop()
    assert wait_until_gone(pids)


def test_the_windows_way_of_stopping_a_tree(start: Start, tmp_path: Path) -> None:
    process = start("ignores_all", str(tmp_path / "signals"))
    pids = read_pids(process)
    terminate_tree(process.pid, timeout=5)
    process.wait(5)
    assert wait_until_gone(pids)
    terminate_tree(process.pid, timeout=5)


def test_text_is_decoded_as_utf8(start: Start) -> None:
    texts = [line.text for line in start("bytes").lines()]
    assert texts == ["Лекция", "bad \ufffd byte", "no newline at end"]


def test_the_child_gets_no_secret_and_no_input(
    start: Start, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SIM_API_KEY", "sk-secret")
    argv = [sys.executable, FAKE, "environment"]
    done = run_to_end(SubprocessRunner(), argv, cwd=tmp_path, timeout=20)
    assert done == Completed(7, (Line("stdout", "False True"),))
    # The runner removes it too, in case a caller passes the full environment.
    leaky = {**child_environment(), "SIM_API_KEY": "sk-secret"}
    process = SubprocessRunner().start(argv, cwd=tmp_path, env=leaky)
    assert [line.text for line in process.lines()] == ["False True"]
    process.wait(5)


def test_waiting_too_long_raises_and_run_to_end_cleans_up(start: Start, tmp_path: Path) -> None:
    process = start("idle")
    with pytest.raises(TimeoutError):
        process.wait(0.05)

    seen: list[RunningProcess] = []
    with pytest.raises(TimeoutError):
        run_to_end(
            SubprocessRunner(),
            [sys.executable, FAKE, "idle"],
            cwd=tmp_path,
            timeout=0.2,
            on_start=seen.append,
        )
    assert wait_until_gone([seen[0].pid])


def test_a_missing_program_raises(tmp_path: Path) -> None:
    with pytest.raises(OSError, match=r".+"):
        SubprocessRunner().start([str(tmp_path / "nothing")], cwd=tmp_path, env={})


def test_run_to_end_keeps_the_streams_apart(tmp_path: Path) -> None:
    script = [*out("a"), Line("stderr", "b"), *out("c")]
    done = run_to_end(FakeRunner([FakeProcess(script)]), ["x"], cwd=tmp_path, timeout=1)
    assert (done.text("stdout"), done.text("stderr")) == (["a", "c"], ["b"])
