"""Opens TubeVault for the person using this computer."""

from __future__ import annotations

import os

from tubevault.infra.app_log import start_app_log
from tubevault.infra.paths import AppPaths
from tubevault.infra.redact import Redactor

from .service import Service


def open_service() -> Service:
    paths = AppPaths.for_user()
    redact = Redactor([os.environ.get("SIM_API_KEY", "")])
    start_app_log(paths.log_dir, redact)
    return Service(paths, redactor=redact)
