"""add, batch and playlist."""

from __future__ import annotations

import codecs
import re
from pathlib import Path
from typing import Annotated

import typer

from tubevault.domain.metadata import PlaylistPreview
from tubevault.domain.models import (
    Container,
    FormatKey,
    Job,
    JobFilter,
    JobOptions,
    JobState,
    LoudnessPreset,
    RightsBasis,
)
from tubevault.domain.urls import InvalidUrl, parse_url, video_url
from tubevault.engine.results import AddResult, AddStatus, BatchResult, Refused

from .exits import ExitCode, refusal_code
from .schema import PlaylistEntryOut, PlaylistOut
from .session import Session
from .text import MIN_ID, duration, label

Format = Annotated[FormatKey | None, typer.Option("--format", help="Quality to download.")]
FileType = Annotated[Container | None, typer.Option("--container", help="File type.")]
Loudness = Annotated[LoudnessPreset | None, typer.Option("--loudness", help="Volume leveling.")]


def options(
    session: Session,
    format_key: FormatKey | None,
    container: Container | None,
    loudness: LoudnessPreset | None,
    public_domain: str | None = None,
) -> JobOptions:
    settings = session.service.settings
    return JobOptions(
        format_key=format_key or settings.default_format,
        container=container,
        loudness_preset=loudness or settings.loudness_preset,
        public_domain_reason=public_domain,
    )


def register(app: typer.Typer) -> None:
    app.command()(add)
    app.command()(batch)
    app.command()(playlist)


def add(
    context: typer.Context,
    urls: Annotated[list[str], typer.Argument(metavar="URL...", help="YouTube video links.")],
    format_key: Format = None,
    container: FileType = None,
    loudness: Loudness = None,
    public_domain: Annotated[
        str | None,
        typer.Option("--public-domain", help="Why this one video is in the public domain."),
    ] = None,
) -> int:
    """Add videos to the queue. Use `run` to download them."""
    session: Session = context.obj
    if public_domain is not None:
        if not public_domain.strip():
            raise typer.BadParameter("give the reason or a source", param_hint="--public-domain")
        if len(urls) > 1:
            raise typer.BadParameter(
                "the reason must be about one video, so add one at a time",
                param_hint="--public-domain",
            )
    session.require_terms()
    if public_domain is not None and not (format_key or container or loudness):
        waiting = _waiting_for_review(session, urls[0])
        for job in waiting:
            _declare_public_domain(session, job, public_domain)
        if waiting:
            _suggest_run(session, True)
            return ExitCode.OK
    opts = options(session, format_key, container, loudness, public_domain)
    code = ExitCode.OK
    created = False
    for url in urls:
        try:
            result = session.service.add_url(url, opts)
            waits = result.job is not None and result.job.state is JobState.NEEDS_REVIEW
            if public_domain is not None and result.job is not None and waits:
                _declare_public_domain(session, result.job, public_domain)
                created = True
                continue
        except Refused as exc:
            session.note(f"{url}: {exc}")
            code = code or refusal_code(exc)
            continue
        created = created or result.status is AddStatus.CREATED
        _show(session, result)
        if public_domain is not None and result.status is AddStatus.DUPLICATE:
            session.note("The reason was not saved, because this video isn't waiting for a review.")
        if result.playlist_id:
            session.note("This link also names a playlist. See it with: tubevault playlist URL")
    _suggest_run(session, created)
    return code


def _waiting_for_review(session: Session, url: str) -> list[Job]:
    """This video's jobs that need a rights basis, whatever quality was chosen for them."""
    try:
        video_id = parse_url(url).video_id
    except InvalidUrl:
        return []  # Nothing waits for a bad link. Adding it next reports the link itself.
    jobs = session.service.list_jobs(JobFilter(states=frozenset({JobState.NEEDS_REVIEW})))
    return [job for job in jobs if job.video_id == video_id]


def _declare_public_domain(session: Session, job: Job, reason: str) -> None:
    session.service.set_rights(job.id, RightsBasis.PUBLIC_DOMAIN, reason)
    session.say(f"{job.id[:MIN_ID]}  Rights confirmed: {label(job)}")


def _show(session: Session, result: AddResult) -> None:
    if result.item is not None:
        path = session.service.media_path(result.item)
        session.say(f"Already saved: {result.item.title} ({path})")
    elif result.job is not None:
        what = "Added" if result.status is AddStatus.CREATED else "Already in the queue"
        session.say(f"{result.job.id[:MIN_ID]}  {what}: {label(result.job)}")


def _suggest_run(session: Session, created: bool) -> None:
    if created:
        session.note("Download with: tubevault run")


def _show_batch(session: Session, result: BatchResult) -> int:
    code = ExitCode.OK
    for line in result.lines:
        if line.result is not None:
            _show(session, line.result)
        else:
            session.note(f"{line.url}: {line.error}")
            code = ExitCode.USAGE
    _suggest_run(session, bool(result.created))
    return code


def batch(
    context: typer.Context,
    file: Annotated[
        Path,
        typer.Argument(
            metavar="FILE", exists=True, dir_okay=False, readable=True, help="One link per line."
        ),
    ],
    format_key: Format = None,
    container: FileType = None,
    loudness: Loudness = None,
) -> int:
    """Add every video in a text file. A # starts a comment."""
    session: Session = context.obj
    urls = read_links(file)
    if not urls:
        raise typer.BadParameter("the file has no links in it", param_hint="FILE")
    session.require_terms()
    opts = options(session, format_key, container, loudness)
    return _show_batch(session, session.service.add_batch(urls, opts))


def read_links(file: Path) -> list[str]:
    """PowerShell and Notepad may save text as UTF-16 or start it with a byte order mark."""
    raw = file.read_bytes()
    is_utf16 = raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
    try:
        text = raw.decode("utf-16" if is_utf16 else "utf-8-sig")
    except UnicodeDecodeError as exc:
        raise typer.BadParameter("save the file as UTF-8 text", param_hint="FILE") from exc
    # A # inside a link belongs to the link.
    lines = (re.sub(r"(^|\s)#.*", "", line).strip() for line in text.splitlines())
    return [line for line in lines if line]


def playlist(
    context: typer.Context,
    url: Annotated[str, typer.Argument(metavar="URL", help="A YouTube playlist link.")],
    select: Annotated[
        str | None, typer.Option("--select", help="Videos to add, such as 1-5,8.")
    ] = None,
    everything: Annotated[bool, typer.Option("--all", help="Add every video.")] = False,
    format_key: Format = None,
    container: FileType = None,
    loudness: Loudness = None,
    as_json: Annotated[bool, typer.Option("--json", help="List the videos as JSON.")] = False,
) -> int:
    """List a playlist's videos, or add some of them."""
    session: Session = context.obj
    if select is not None and everything:
        raise typer.BadParameter("use either --select or --all", param_hint="--select")
    if as_json and (everything or select is not None):
        raise typer.BadParameter("only works without --select and --all", param_hint="--json")
    ranges = None if select is None else parse_ranges(select)
    session.require_terms()
    session.note("Reading the playlist...")
    preview = session.service.expand_playlist(url)
    if as_json:
        session.json(_playlist_out(preview))
        return ExitCode.OK
    if preview.skipped:
        session.note(f"{preview.skipped} unavailable videos are left out.")
    if not everything and ranges is None:
        _list_playlist(session, preview)
        return ExitCode.OK
    count = len(preview.entries)
    numbers = range(1, count + 1) if ranges is None else pick(ranges, count)
    urls = [video_url(preview.entries[number - 1].id) for number in numbers]
    opts = options(session, format_key, container, loudness)
    return _show_batch(session, session.service.add_batch(urls, opts, playlist=preview))


def _playlist_out(preview: PlaylistPreview) -> PlaylistOut:
    entries = [
        PlaylistEntryOut(
            number=number,
            video_id=entry.id,
            url=video_url(entry.id),
            title=entry.title,
            channel=entry.channel,
            duration_s=entry.duration,
        )
        for number, entry in enumerate(preview.entries, 1)
    ]
    return PlaylistOut(id=preview.id, title=preview.title, skipped=preview.skipped, entries=entries)


def _list_playlist(session: Session, preview: PlaylistPreview) -> None:
    session.say(preview.title or preview.id)
    for number, entry in enumerate(preview.entries, 1):
        session.say(f"{number:>4}  {duration(entry.duration):>8}  {entry.title or entry.id}")
    if preview.entries:
        session.note("Add some with --select 1-5,8 or all with --all.")


def parse_ranges(text: str) -> list[tuple[int, int]]:
    """Read "1-5,8". The order is kept, and nothing is counted out yet."""
    ranges = []
    for part in text.split(","):
        match = re.fullmatch(r"\s*([0-9]{1,6})\s*(?:-\s*([0-9]{1,6})\s*)?", part)
        first = int(match[1]) if match else 0
        last = int(match[2] or first) if match else 0
        if not 1 <= first <= last:
            raise typer.BadParameter(
                f"{part.strip()!r} is not a number or a range like 1-5", param_hint="--select"
            )
        ranges.append((first, last))
    return ranges


def pick(ranges: list[tuple[int, int]], count: int) -> list[int]:
    """The chosen numbers without repeats."""
    if any(last > count for _, last in ranges):
        raise typer.BadParameter(f"the playlist has {count} videos", param_hint="--select")
    numbers = (number for first, last in ranges for number in range(first, last + 1))
    return list(dict.fromkeys(numbers))
