"""A small program that misbehaves on request, for tests that need a real process.

Usage: fake_ytdlp.py MODE [SIGNAL_FILE]
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import FrameType


def record_signals(target: Path, ignored: set[str]) -> None:
    def handle(signum: int, _frame: FrameType | None) -> None:
        name = signal.Signals(signum).name
        with target.open("a", encoding="utf-8") as handle_:
            handle_.write(name + "\n")
        if name not in ignored:
            os._exit(1)

    signal.signal(signal.SIGINT, handle)
    signal.signal(signal.SIGTERM, handle)


def sleep_forever() -> None:
    while True:
        time.sleep(0.05)


def main() -> None:
    mode = sys.argv[1]
    if mode == "flood":
        print("start", flush=True)
        sys.stderr.write(("x" * 99 + "\n") * 10_000)
        sys.stderr.flush()
        print("end", flush=True)
    elif mode == "bytes":
        sys.stdout.buffer.write("Лекция\r\n".encode() + b"bad \xff byte\nno newline at end")
    elif mode == "environment":
        print("SIM_API_KEY" in os.environ, sys.stdin.read() == "", flush=True)
        sys.exit(7)
    elif mode == "grandchild":
        record_signals(Path(sys.argv[2]), {"SIGINT"})
        print(os.getpid(), flush=True)
        sleep_forever()
    elif mode in {"polite", "ignores_sigint", "ignores_all", "stubborn_grandchild"}:
        target = Path(sys.argv[2])
        ignored = {"ignores_sigint": {"SIGINT"}, "ignores_all": {"SIGINT", "SIGTERM"}}
        record_signals(target, ignored.get(mode, set()))
        child_mode = "grandchild" if mode == "stubborn_grandchild" else "idle"
        subprocess.Popen([sys.executable, __file__, child_mode, str(target.with_suffix(".child"))])
        print(os.getpid(), flush=True)
        sleep_forever()
    elif mode == "idle":
        print(os.getpid(), flush=True)
        try:
            sleep_forever()
        except KeyboardInterrupt:
            sys.exit(1)


if __name__ == "__main__":
    main()
