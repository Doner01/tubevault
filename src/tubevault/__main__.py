"""Lets `python -m tubevault` do the same as `tubevault`."""

import sys

from tubevault.cli.main import main

sys.exit(main())
