"""Runs commands of the command line in tests."""

from __future__ import annotations

import io
from collections.abc import Callable
from dataclasses import dataclass, field

import pytest

from fakes.world import World
from tubevault.cli.main import main
from tubevault.cli.session import Session
from tubevault.engine.service import Service


@dataclass(frozen=True)
class Result:
    code: int
    out: str
    err: str


@dataclass
class Cli:
    """Runs commands on a simulated computer. Each one opens TubeVault anew, as a real one does."""

    world: World
    capsys: pytest.CaptureFixture[str]
    monkeypatch: pytest.MonkeyPatch
    while_waiting: list[Callable[[], None]] = field(default_factory=list)
    """Each wait does the next of these."""

    opened: Service | None = None
    """The service of the command that is running."""

    def open(self) -> Service:
        self.opened = self.world.open()
        return self.opened

    def wait(self, seconds: float) -> None:
        workers, self.world.workers[:] = list(self.world.workers), []
        for work in workers:
            work()
        if self.while_waiting:
            self.while_waiting.pop(0)()
        self.world.advance(seconds)

    def __call__(self, *argv: str, answer: str | None = None, secret: str = "") -> Result:
        """answer is what the user types. Without one there is no terminal to ask in."""
        self.monkeypatch.setattr("sys.stdin", io.StringIO(answer or ""))
        self.capsys.readouterr()
        session = Session(self.open, self.wait, lambda: answer is not None, lambda _p: secret)
        code = main(argv, session)
        captured = self.capsys.readouterr()
        return Result(code, captured.out, captured.err)
