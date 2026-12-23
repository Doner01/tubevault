"""archive search and export."""

from __future__ import annotations

from typing import Annotated

import typer

from tubevault.domain.models import ArchiveQuery

from .exits import ExitCode
from .queue import AsJson
from .schema import ArchiveOut, ItemOut
from .session import Session
from .text import duration, size


def register(app: typer.Typer) -> None:
    archive = typer.Typer(no_args_is_help=True, help="The videos you have saved.")
    archive.callback()(lambda: None)
    archive.command()(search)
    app.add_typer(archive, name="archive")
    app.command()(export)


def search(
    context: typer.Context,
    text: Annotated[str, typer.Argument(metavar="TEXT", help='Words to find. "" finds all.')],
    limit: Annotated[int, typer.Option("--limit", min=1, max=1000)] = 100,
    as_json: AsJson = False,
) -> int:
    """Find saved videos by title or channel."""
    session: Session = context.obj
    query = ArchiveQuery(text=text, limit=limit)
    items = session.service.search_archive(query)
    total = session.service.count_archive(query)
    if as_json:
        found = [ItemOut.of(item, session.service.media_path(item)) for item in items]
        session.json(ArchiveOut(total=total, items=found))
        return ExitCode.OK
    for item in items:
        session.say(item.title)
        facts = [
            item.channel or "Unknown channel",
            duration(item.duration_s),
            item.format_key.value,
            size(item.size_bytes),
        ]
        session.say(f"    {', '.join(facts)}")
        path = session.service.media_path(item)
        session.say(f"    {path}")
        if not path.is_file():
            session.say("    The file is missing.")
    session.note(f"{total} found." if total == len(items) else f"{len(items)} of {total} shown.")
    return ExitCode.OK


def export(
    context: typer.Context,
    vault: Annotated[bool, typer.Option("--vault", help="Only the study notes.")] = False,
    jsonl: Annotated[bool, typer.Option("--jsonl", help="Only archive.jsonl.")] = False,
) -> int:
    """Write the study notes and archive.jsonl again. Your own text in notes is kept."""
    session: Session = context.obj
    both = vault == jsonl
    report = session.service.rebuild_exports(notes=vault or both, jsonl=jsonl or both)
    if jsonl or both:
        session.note(f"archive.jsonl: {report.items} videos")
    if vault or both:
        session.note(f"Study notes: {report.notes_written} of {report.items} written")
    for item in report.note_problems:
        session.note(f"Left unchanged: {item.vault_rel_path or item.title}")
    return ExitCode.ERROR if report.note_problems else ExitCode.OK
