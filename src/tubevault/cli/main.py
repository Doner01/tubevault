"""The entry point. Every way a command can end is turned into an exit code here."""

from __future__ import annotations

import io
import logging
import sys
from collections.abc import Sequence
from typing import Annotated

import typer

from tubevault import __version__
from tubevault.engine.results import Refused
from tubevault.engine.service import DatabaseError

from . import adding, doctor, library, queue, running, sim
from .exits import CliError, ExitCode, refusal_code
from .session import Session

_log = logging.getLogger(__name__)


def _show_version(wanted: bool) -> None:
    if wanted:
        print(f"tubevault {__version__}")
        raise typer.Exit


def _root(
    _version: Annotated[
        bool,
        typer.Option("--version", callback=_show_version, is_eager=True, help="Show the version."),
    ] = False,
) -> None:
    """Save YouTube videos you are allowed to keep: your own, Creative Commons, public domain."""


def gui() -> int:
    """Open the window."""
    from tubevault.gui.app import run  # Qt is slow to load, and only this command needs it.

    return run()


def build() -> typer.Typer:
    app = typer.Typer(
        name="tubevault",
        no_args_is_help=True,
        add_completion=False,
        rich_markup_mode=None,
        context_settings={"help_option_names": ["-h", "--help"]},
    )
    app.callback()(_root)
    app.command()(gui)
    for commands in (adding, running, queue, library, doctor, sim):
        commands.register(app)
    return app


def main(argv: Sequence[str] | None = None, session: Session | None = None) -> int:
    """Run one command and return its exit code."""
    session = session or Session()
    for stream in (sys.stdout, sys.stderr):
        # An old Windows code page can't show every title. A "?" is better than a crash.
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="replace")
    try:
        try:
            return _run(argv, session)
        finally:
            session.close()
    except KeyboardInterrupt:
        session.note("Interrupted.")
        return ExitCode.INTERRUPTED
    except CliError as exc:
        session.note(str(exc))
        return exc.code
    except Refused as exc:
        session.note(str(exc))
        return refusal_code(exc)
    except DatabaseError as exc:
        _log.exception("the database failed")
        session.note(f"The database reported an error: {exc}")
        return ExitCode.ERROR
    except Exception as exc:  # noqa: BLE001 - the last place that can explain it to the user
        _log.exception("unexpected error")
        session.note(f"Unexpected error: {type(exc).__name__}: {exc}")
        return ExitCode.ERROR


def _run(argv: Sequence[str] | None, session: Session) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    if (
        len(raw_args) > 2
        and raw_args[0] == "sim"
        and raw_args[1] == "set-key"
        and not any(flag in ("-h", "--help") for flag in raw_args[2:])
    ):
        # Never let Click echo a mistakenly passed API key back to stderr.
        session.note("Error: sim set-key takes no arguments. Enter the key at the hidden prompt.")
        return ExitCode.USAGE
    try:
        code = build()(args=argv, prog_name="tubevault", standalone_mode=False, obj=session)
    except typer.TyperException as exc:
        usage = getattr(exc, "ctx", None)
        message = exc.format_message()
        if type(exc).__name__ == "NoArgsIsHelpError":
            print(message, file=sys.stderr)
        else:
            session.note(f"Error: {message}")
            if usage is not None:
                session.note(f"Help: {usage.command_path} --help")
        return ExitCode.USAGE
    return code if isinstance(code, int) else ExitCode.OK
