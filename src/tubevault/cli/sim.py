"""sim set-key and sim test (section 7)."""

from __future__ import annotations

import typer

from tubevault.engine.results import Refused
from tubevault.engine.service import SecretStatus

from .exits import CliError, ExitCode
from .queue import AsJson
from .schema import SimTestOut
from .session import Session


def register(app: typer.Typer) -> None:
    sim = typer.Typer(no_args_is_help=True, help="Optional Sim workflow hook.")
    sim.callback()(lambda: None)
    sim.command("set-key")(set_key)
    sim.command("test")(check_connection)
    app.add_typer(sim, name="sim")


def set_key(context: typer.Context) -> int:
    """Save the Sim API key in the OS keychain, read from a hidden prompt."""
    session: Session = context.obj
    if not session.is_terminal():
        raise CliError(
            "Run this command in a terminal so the API key can be entered privately.",
            ExitCode.USAGE,
        )
    status = session.service.sim_key_status()
    if not status.keychain_available:
        raise CliError(
            status.keychain_detail or "No secure OS keychain is available.",
            ExitCode.DEPENDENCY,
        )
    key = session.read_secret("Sim API key: ").strip()
    if not key:
        raise CliError("No API key was entered.", ExitCode.USAGE)
    try:
        updated = session.service.set_sim_key(key)
    except Refused as exc:
        raise CliError(str(exc), ExitCode.DEPENDENCY) from exc
    session.note("Sim API key saved in the OS keychain.")
    if updated.source is SecretStatus.ENVIRONMENT:
        session.note("Note: SIM_API_KEY is set in the environment and takes precedence.")
    return ExitCode.OK


def check_connection(context: typer.Context, as_json: AsJson = False) -> int:
    """Read-only check against Sim. Does not execute the workflow."""
    session: Session = context.obj
    key_status = session.service.sim_key_status()
    result = session.service.test_sim_connection()
    if as_json:
        session.json(
            SimTestOut(
                ok=result.ok,
                http_status=result.http_status,
                key_source=key_status.source,
                workflow_id=session.service.settings.sim.workflow_id,
                message=result.message,
            )
        )
    session.note(result.message)
    return ExitCode.OK if result.ok else ExitCode.ERROR
