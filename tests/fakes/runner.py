"""In-memory stand-ins for real processes (section 11.1)."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from tubevault.infra.process import Line


def out(*texts: str) -> list[Line]:
    return [Line("stdout", text) for text in texts]


def err(*texts: str) -> list[Line]:
    return [Line("stderr", text) for text in texts]


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0


@dataclass
class FakeProcess:
    """Set clock to make the process hang: wait() then uses up its timeout in fake time."""

    script: Sequence[Line] = ()
    exit_code: int = 0
    pid: int = 4242
    stopped: bool = False
    clock: FakeClock | None = None

    def lines(self) -> Iterator[Line]:
        for line in self.script:
            if self.stopped:
                return
            yield line

    def stop(self) -> None:
        self.stopped = True

    def kill(self) -> None:
        self.stopped = True

    def wait(self, timeout: float | None = None) -> int:
        if self.clock and not self.stopped:
            assert timeout is not None, "this would hang forever"
            self.clock.now += timeout
            raise TimeoutError
        return 1 if self.stopped else self.exit_code


@dataclass
class FakeRunner:
    """Replays processes in order. An OSError in the list is raised instead of starting."""

    processes: list[FakeProcess | OSError]
    calls: list[list[str]] = field(default_factory=list)
    on_start: Callable[[list[str]], None] | None = None

    def start(self, argv: Sequence[str], *, cwd: Path, env: Mapping[str, str]) -> FakeProcess:
        assert "SIM_API_KEY" not in env
        self.calls.append(list(argv))
        if self.on_start:
            self.on_start(list(argv))
        process = self.processes.pop(0)
        if isinstance(process, OSError):
            raise process
        return process
