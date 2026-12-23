"""list, log, pause, resume, cancel, retry and channels."""

from __future__ import annotations

from typing import Annotated, Final

import typer

from tubevault.domain.models import JobEvent, JobFilter, JobState, RightsBasis, to_iso
from tubevault.engine.results import Refused

from .adding import FileType, Format, Loudness
from .exits import CliError, ExitCode
from .schema import JobOut, JobsOut, LogOut
from .session import Session
from .text import label, problem, progress, short_ids

FOLLOW_S: Final = 0.5
_ENDED: Final = frozenset({JobState.COMPLETED, JobState.CANCELLED, JobState.FAILED})
_HIDDEN: Final = frozenset({JobState.COMPLETED, JobState.CANCELLED})
JobId = Annotated[str, typer.Argument(metavar="ID", help="The job, as shown by `list`.")]
AsJson = Annotated[bool, typer.Option("--json", help="Print JSON for scripts.")]


def register(app: typer.Typer) -> None:
    app.command("list")(list_jobs)
    app.command()(log)
    app.command()(pause)
    app.command()(resume)
    app.command()(cancel)
    app.command()(retry)
    channels = typer.Typer(no_args_is_help=True, help="The channels you control.")
    channels.callback()(lambda: None)
    channels.command("add")(add_channel)
    app.add_typer(channels, name="channels")


def list_jobs(
    context: typer.Context,
    states: Annotated[
        list[JobState] | None,
        typer.Option("--state", help="Only this state. Can be given more than once."),
    ] = None,
    as_json: AsJson = False,
) -> int:
    """Show the queue. Finished and cancelled videos need --state."""
    session: Session = context.obj
    everything = session.service.list_jobs(JobFilter())
    shown = frozenset(states) if states else frozenset(JobState) - _HIDDEN
    jobs = [job for job in everything if job.state in shown]
    if as_json:
        session.json(JobsOut(jobs=[JobOut.of(job) for job in jobs]))
        return ExitCode.OK
    short = short_ids([job.id for job in everything])
    width = max((len(short[job.id]) for job in jobs), default=0)
    for job in jobs:
        state = job.state.value.replace("_", " ")
        session.say(f"{short[job.id]:<{width}}  {state:<12}  {label(job)}")
        if job.state is JobState.RUNNING:
            session.say(f"{'':<{width}}  {progress(job.stage, job.progress)}")
        elif (reason := problem(job)) is not None:
            session.say(f"{'':<{width}}  {reason}")
    if not jobs:
        session.note("Nothing to show.")
    return ExitCode.OK


def log(
    context: typer.Context,
    job_id: JobId,
    follow: Annotated[
        bool, typer.Option("--follow", help="Keep going until the job ends.")
    ] = False,
    tail: Annotated[int, typer.Option("--tail", min=0, help="How many lines to show.")] = 500,
    as_json: AsJson = False,
) -> int:
    """Show what happened to a video and what the programs printed."""
    session: Session = context.obj
    if follow and as_json:
        raise typer.BadParameter("doesn't work together with --follow", param_hint="--json")
    job = session.job(job_id)
    if as_json:
        events = session.service.job_events(job.id)
        session.json(LogOut.of(job, events, session.service.read_log(job.id, tail)))
        return ExitCode.OK
    session.say(label(job))
    seen = _show_events(session, session.service.job_events(job.id), 0)
    if not follow:
        for line in session.service.read_log(job.id, tail):
            session.say(line)
        return ExitCode.OK
    follower = session.service.follow_log(job.id)
    lines = follower.read()
    lines = lines[max(0, len(lines) - tail) :]
    while True:
        for line in lines:
            session.say(line)
        # Look at the state first. Whatever was written before it changed is then still read.
        ended = session.service.get_job(job.id).state in _ENDED
        lines = follower.read()
        seen = _show_events(session, session.service.job_events(job.id), seen)
        if ended:
            for line in lines:
                session.say(line)
            return ExitCode.OK
        if not lines:
            session.wait(FOLLOW_S)
            lines = follower.read()


def _show_events(session: Session, events: list[JobEvent], after: int) -> int:
    """Show events newer than the given one. Returns the newest."""
    for event in events:
        if event.id > after:
            session.say(f"{to_iso(event.ts)}  {event.message}")
            after = event.id
    return after


def pause(context: typer.Context, job_id: JobId) -> int:
    """Pause a waiting or running download. Its partial files are kept."""
    session: Session = context.obj
    job = session.job(job_id)
    session.service.pause(job.id)
    paused = session.service.get_job(job.id).state is JobState.PAUSED
    session.note(f"{'Paused' if paused else 'Pausing'}: {label(job)}")
    return ExitCode.OK


def resume(context: typer.Context, job_id: JobId) -> int:
    """Continue a paused download from where it was."""
    session: Session = context.obj
    session.require_terms()
    job = session.job(job_id)
    session.service.resume(job.id)
    session.note(f"Back in the queue: {label(job)}")
    return ExitCode.OK


def cancel(context: typer.Context, job_id: JobId) -> int:
    """Remove a video from the queue and delete its partial files."""
    session: Session = context.obj
    job = session.job(job_id)
    session.service.cancel(job.id)
    cancelled = session.service.get_job(job.id).state is JobState.CANCELLED
    session.note(f"{'Cancelled' if cancelled else 'Cancelling'}: {label(job)}")
    return ExitCode.OK


def retry(
    context: typer.Context,
    job_id: JobId,
    format_key: Format = None,
    container: FileType = None,
    loudness: Loudness = None,
) -> int:
    """Try a failed download again, optionally in another quality."""
    session: Session = context.obj
    session.require_terms()
    job = session.job(job_id)
    session.service.retry(
        job.id, format_key=format_key, container=container, loudness_preset=loudness
    )
    session.note(f"Back in the queue: {label(job)}")
    return ExitCode.OK


def add_channel(
    context: typer.Context,
    channel_id: Annotated[str, typer.Argument(metavar="ID", help="It starts with UC.")],
    yes: Annotated[bool, typer.Option("--yes", help="Confirm that you control it.")] = False,
) -> int:
    """Add a channel you control, so that its videos count as your own uploads."""
    session: Session = context.obj
    if channel_id not in session.service.settings.own_channel_ids:
        if not yes:
            if not session.is_terminal():
                raise CliError("Add --yes to confirm that you control it.", ExitCode.USAGE)
            if not session.confirm(f"Do you control the channel {channel_id}?"):
                raise CliError("Nothing was changed.", ExitCode.USAGE)
        session.service.add_own_channel(channel_id)
    session.note(f"{channel_id} is one of your channels.")
    for job in session.service.list_jobs(JobFilter(states=frozenset({JobState.NEEDS_REVIEW}))):
        if job.channel_id == channel_id:
            try:
                session.service.set_rights(job.id, RightsBasis.OWN_UPLOAD, None)
            except Refused as exc:
                session.note(f"{label(job)}: {exc}")
            else:
                session.note(f"Rights confirmed: {label(job)}")
    return ExitCode.OK
