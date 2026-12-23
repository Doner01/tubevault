"""A stand-in for ffmpeg, for tests that need real pipes and a real output file.

It accepts the app's own ffmpeg arguments. If the input's name contains "endless", it writes
half a file, reports some progress and then runs until it is stopped.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

REPORT = """{
	"input_i" : "-21.79",
	"input_tp" : "-14.45",
	"input_lra" : "0.10",
	"input_thresh" : "-31.79",
	"normalization_type" : "linear",
	"target_offset" : "0.01"
}
"""


def main() -> None:
    arguments = sys.argv[1:]
    source = arguments[arguments.index("-i") + 1]
    if "-progress" in arguments:
        with Path(arguments[-1]).open("wb") as output:
            output.write(b"half")
            output.flush()
            print("out_time_us=5000000", flush=True)
            while "endless" in Path(source).name:
                time.sleep(0.05)
            output.write(b" and the rest")
    sys.stderr.write((" " * 98 + "x\n") * 10_000)
    sys.stderr.write(REPORT)
    print("out_time_us=10000000", flush=True)


if __name__ == "__main__":
    main()
