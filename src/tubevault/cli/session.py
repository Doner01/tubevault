"""What every command shares: the service, the terminal and the one-time notice."""

from __future__ import annotations

import getpass
import shutil
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from pydantic import BaseModel

from tubevault.domain.models import Job, JobFilter
from tubevault.domain.rights import TERMS_NOTICE, TERMS_URL
from tubevault.engine.service import Service
from tubevault.engine.startup import open_service

from .exits import CliError, ExitCode
from .text import MIN_ID, clean


def _is_terminal() -> bool:
    return sys.stdin.isatty() and sys.stderr.isatty()


@dataclass
class Session:
    """Data goes to stdout and everything else to stderr, so output can be piped."""

    open_service: Callable[[], Service] = open_service
    wait: Callable[[float], None] = time.sleep
    is_terminal: Callable[[], bool] = _is_terminal
    read_secret: Callable[[str], str] = getpass.getpass
    _service: Service | None = None
    _line: str = field(default="", init=False)

    @property
    def service(self) -> Service:
        """Opened by the first command that needs it, so --help touches nothing."""
        if self._service is None:
            self._service = self.open_service()
            copy = self._service.corrupt_settings_copy
            if copy is not None:
                self.note(
                    f"The settings file was damaged, so the defaults are used. It is kept as {copy}"
                )
        return self._service

    def close(self) -> None:
        if self._service is not None:
            self._service.close()
            self._service = None

    # Output

    def say(self, text: str = "") -> None:
        self.live("")
        print(clean(text), flush=True)

    def note(self, text: str) -> None:
        self.live("")
        print(clean(text), file=sys.stderr, flush=True)

    def json(self, document: BaseModel) -> None:
        print(document.model_dump_json(indent=2, ensure_ascii=True), flush=True)

    def live(self, text: str) -> None:
        """Replace the line that shows progress. Nothing is shown outside a terminal."""
        if text == self._line or not self.is_terminal():
            return
        width = shutil.get_terminal_size().columns - 1
        shown = clean(text)[:width]
        print(f"\r{' ' * len(self._line)}\r{shown}", end="", file=sys.stderr, flush=True)
        self._line = shown

    # Questions

    def confirm(self, question: str) -> bool:
        print(f"{clean(question)} [y/N] ", end="", file=sys.stderr, flush=True)
        return sys.stdin.readline().strip().casefold() in ("y", "yes")

    def require_terms(self) -> None:
        """Show the notice about YouTube's terms once, before anything can be downloaded."""
        if self.service.settings.tos_acknowledged_at is not None:
            return
        self.note(TERMS_NOTICE)
        self.note(TERMS_URL)
        if not self.is_terminal():
            raise CliError(
                "Run this command once in a terminal to confirm that you have read this.",
                ExitCode.USAGE,
            )
        if not self.confirm("Have you read and understood this?"):
            raise CliError("Nothing was done.", ExitCode.USAGE)
        self.service.acknowledge_terms()

    def job(self, text: str) -> Job:
        """Find a job by its ID or the beginning of it."""
        wanted = text.strip().lower()
        found = [job for job in self.service.list_jobs(JobFilter()) if job.id.startswith(wanted)]
        if len(wanted) < 4 or not found:
            raise CliError(
                f"There is no job {text!r}. See them with: tubevault list", ExitCode.USAGE
            )
        if len(found) > 1:
            raise CliError(
                f"More than one job starts with {text!r}. Use at least {MIN_ID} characters, "
                "or as many as `tubevault list` shows.",
                ExitCode.USAGE,
            )
        return found[0]
