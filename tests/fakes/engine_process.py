"""TubeVault's engine as a process of its own, so that a test can kill it for real.

engine_process.py <folder> <moment>. It runs the queue until the moment comes, and then hangs.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

from fakes.world import World
from tubevault.domain.models import Stage
from tubevault.engine.archiver import Archiver
from tubevault.engine.events import Event, JobChanged
from tubevault.infra import process
from tubevault.infra.process import RunningProcess, SubprocessRunner

FINALIZE = ("before_move", "after_move", "after_commit")


class RealPrograms:
    """Starts every fake program as a real process."""

    def __init__(self, moment: str, marker: Path) -> None:
        self._runner = SubprocessRunner()
        self._start = [sys.executable, str(Path(__file__).with_name("fake_program.py"))]
        self._start += [moment, str(marker)]

    def start(self, argv: Sequence[str], *, cwd: Path, env: Mapping[str, str]) -> RunningProcess:
        path = {"PYTHONPATH": str(Path(__file__).parents[1])}
        return self._runner.start([*self._start, *argv], cwd=cwd, env={**env, **path})


def main() -> None:
    root, moment = Path(sys.argv[1]), sys.argv[2]
    marker = root / "marker"
    (root / "engine.pid").write_text(str(os.getpid()))

    def hang(*_: object) -> None:
        marker.touch()
        time.sleep(60)

    def hang_before_move(event: Event) -> None:
        if isinstance(event, JobChanged) and event.job.stage is Stage.FINALIZE:
            hang()

    world = World(
        root,
        first_id=1000,
        runner=RealPrograms("none" if moment in FINALIZE else moment, marker),
        process_started_at=process.process_started_at,
    )
    if moment == "before_move":
        world.service.subscribe(hang_before_move)
    elif moment == "after_move":
        Archiver.commit = hang  # type: ignore[method-assign, assignment]
    elif moment == "after_commit":
        Archiver._after_commit = hang  # type: ignore[method-assign, assignment]
    assert world.service.acquire()
    world.run()


if __name__ == "__main__":
    main()
