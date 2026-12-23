"""One of the fake programs as a real process: fake_program.py <moment> <marker> <command...>.

At the given moment it writes down its PID, creates the marker file and hangs, like a
download that is still running when TubeVault is killed.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import cast

from fakes.tools import FakeTools, Moment


def main() -> int:
    moment, marker, *argv = sys.argv[1:]

    def hang() -> None:
        Path(marker).with_name("program.pid").write_text(str(os.getpid()))
        Path(marker).touch()
        time.sleep(60)

    # Only the check of the finished file should hang, not the one before measuring.
    before_measuring = moment == "inspect" and "normalized" not in argv[-1]
    tools = FakeTools(Path(argv[0]).parent)
    if moment != "none" and not before_measuring:
        tools.during(cast("Moment", moment), hang)
    process = tools.start(argv, cwd=Path.cwd(), env={})
    for line in process.lines():
        print(line.text, file=getattr(sys, line.stream), flush=True)
    return process.wait()


if __name__ == "__main__":
    sys.exit(main())
