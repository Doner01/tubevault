"""Study Vault notes (section 5.5). The user's own text must survive every re-export."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Final

import yaml

from tubevault.domain.metadata import Chapter
from tubevault.domain.models import ArchiveItem, RightsBasis
from tubevault.domain.rights import attribution_text
from tubevault.infra.files import VAULT_NAME, write_atomic

BEGIN: Final = "<!-- tubevault:begin -->"
END: Final = "<!-- tubevault:end -->"
_AFTER: Final = "\n## My notes\n\n## Questions to review\n"

_URL: Final = re.compile(r"https?://[^\s<>\"\\]+")
_SPECIAL: Final = re.compile(r"([\\`*_\[\]|~#$])")
_LIST_START: Final = re.compile(r"^(\s*)([-+=])", re.MULTILINE)
_NUMBER_START: Final = re.compile(r"^(\s*\d+)([.)])", re.MULTILINE)
_INDENT: Final = re.compile(r"^[ \t]+", re.MULTILINE)
_LINE_BREAKS: Final = re.compile(r"\r\n?|[\x0b\x0c\x1c-\x1e\x85\u2028\u2029]")
_CONTROL: Final = re.compile(r"[\x00-\x08\x0e-\x1f\x7f-\x9f\ufeff\ufffe\uffff\ud800-\udfff]")

FrontValue = str | date | None


class BrokenNote(Exception):
    """The note's markers or properties cannot be found safely, so it was left alone."""


class _Dumper(yaml.SafeDumper):
    pass


class _Quoted(str):
    __slots__ = ()


_Dumper.add_representer(
    _Quoted, lambda dumper, value: dumper.represent_scalar("tag:yaml.org,2002:str", value, '"')
)


def escape(text: str) -> str:
    """Make untrusted text show up literally in Markdown. Web links stay clickable."""
    text = _CONTROL.sub("", _LINE_BREAKS.sub("\n", text))
    pieces: list[str] = []
    end = 0
    for match in _URL.finditer(text):
        pieces += [_escape_plain(text[end : match.start()]), f"<{match.group()}>"]
        end = match.end()
    pieces.append(_escape_plain(text[end:]))
    escaped = _INDENT.sub("", "".join(pieces))
    escaped = _LIST_START.sub(r"\1\\\2", escaped)
    return _NUMBER_START.sub(r"\1\\\2", escaped)


def _escape_plain(text: str) -> str:
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return _SPECIAL.sub(r"\\\1", text)


def _one_line(text: str) -> str:
    return " ".join(_CONTROL.sub("", _LINE_BREAKS.sub(" ", text)).split())


def _clock(seconds: float, *, hours: bool = False) -> str:
    minutes, second = divmod(int(seconds), 60)
    hour, minute = divmod(minutes, 60)
    return f"{hour:02}:{minute:02}:{second:02}" if hour or hours else f"{minute:02}:{second:02}"


def front_matter(item: ArchiveItem) -> dict[str, FrontValue]:
    """The properties TubeVault owns. tags is only written once, so the user can change it."""

    def text(value: str | None) -> FrontValue:
        return None if value is None else _Quoted(_one_line(value))

    return {
        "video_id": _Quoted(item.video_id),
        "title": text(item.title),
        "channel": text(item.channel),
        "url": _Quoted(item.canonical_url),
        "upload_date": item.upload_date,
        "duration": None
        if item.duration_s is None
        else _Quoted(_clock(item.duration_s, hours=True)),
        "rights_basis": item.rights_basis.value,
        "license": text(item.license_raw),
        "media": _Quoted((PurePosixPath("..") / item.rel_path).as_posix()),
    }


def _entry(key: str, value: object) -> str:
    dumped = yaml.dump(
        {key: value}, Dumper=_Dumper, allow_unicode=True, width=float("inf"), sort_keys=False
    )
    return dumped.rstrip("\n")


def body(item: ArchiveItem, description: str | None, chapters: tuple[Chapter, ...]) -> str:
    """The text between the two markers."""
    title = escape(_one_line(item.title))
    credit = attribution_text(
        title,
        escape(_one_line(item.channel)) if item.channel else None,
        item.canonical_url,
        item.rights_basis,
        source=f"[source]({item.canonical_url})",
    )
    label = "Attribution" if item.rights_basis is RightsBasis.CREATIVE_COMMONS else "Source"
    parts = [f"# {title}", f"**{label}:** {credit}"]
    if chapters:
        lines = [
            f"- [{_clock(c.start_time)}]({item.canonical_url}&t={int(c.start_time)}s) "
            f"{escape(_one_line(c.title or 'Untitled'))}"
            for c in chapters
        ]
        parts.append("\n".join(["## Chapters", *lines]))
    if description and description.strip():
        parts.append(f"## Description\n{escape(description.strip())}")
    return "\n\n".join(parts)


def new_note(front: Mapping[str, FrontValue], text: str) -> str:
    properties = [_entry(key, value) for key, value in front.items() if value is not None]
    lines = ["---", *properties, "tags: [tubevault]", "---", BEGIN, text, END]
    return "\n".join(lines) + "\n" + _AFTER


def merge_note(old: str, front: Mapping[str, FrontValue], text: str) -> str:
    """Replace only what TubeVault owns, or raise BrokenNote."""
    newline = "\r\n" if "\r\n" in old.partition("\n")[0] + "\n" else "\n"
    if old.count(BEGIN) != 1 or old.count(END) != 1:
        raise BrokenNote("The markers around TubeVault's part are missing or repeated.")
    begin, end = old.index(BEGIN) + len(BEGIN), old.index(END)
    if begin > end:
        raise BrokenNote("The markers around TubeVault's part are in the wrong order.")
    start, stop = _front_span(old)
    if stop > begin:
        raise BrokenNote("The note's properties are not at the top.")
    inner = f"\n{text}\n".replace("\n", newline)
    properties = _merge_front(old[start:stop], front, newline)
    return old[:start] + properties + old[stop:begin] + inner + old[end:]


def _front_span(note: str) -> tuple[int, int]:
    """Where the properties sit between the two --- lines."""
    match = re.match(r"\ufeff?---[ \t]*\r?\n(.*?)^---[ \t]*\r?$", note, re.DOTALL | re.MULTILINE)
    if match is None:
        raise BrokenNote("The note's properties are missing.")
    return match.span(1)


def _merge_front(old: str, front: Mapping[str, FrontValue], newline: str) -> str:
    try:
        node = yaml.compose(old, Loader=yaml.SafeLoader)
    except yaml.YAMLError as exc:
        raise BrokenNote("The note's properties are not valid YAML.") from exc
    if node is not None and (not isinstance(node, yaml.MappingNode) or node.flow_style):
        raise BrokenNote("The note's properties are not a simple list of names and values.")
    spans: dict[str, tuple[int, int]] = {}
    for key, value in node.value if node is not None else ():
        if key.value not in front:
            continue
        if (
            key.value in spans
            or not isinstance(value, yaml.ScalarNode)
            or value.style in ("|", ">")
        ):
            raise BrokenNote(f"The property '{key.value}' was changed in a way that can't be kept.")
        spans[key.value] = (key.start_mark.index, value.end_mark.index)
    merged = old
    for name, (start, stop) in sorted(spans.items(), key=lambda span: span[1], reverse=True):
        merged = merged[:start] + _entry(name, front[name]) + merged[stop:]
    missing = [name for name, value in front.items() if name not in spans and value is not None]
    return merged + "".join(_entry(name, front[name]) + newline for name in missing)


def conflict_path(note: Path) -> Path:
    return note.with_name(f"{note.stem}.new.md")


def write_note(
    note: Path, item: ArchiveItem, description: str | None, chapters: tuple[Chapter, ...]
) -> None:
    """Create or update a note.

    If it cannot be updated safely, the fresh version goes beside it and BrokenNote is raised.
    """
    front = front_matter(item)
    text = body(item, description, chapters)
    try:
        old = note.read_bytes()
    except FileNotFoundError:
        write_atomic(note, new_note(front, text).encode())
        return
    try:
        merged = merge_note(old.decode("utf-8"), front, text).encode()
    except (BrokenNote, UnicodeDecodeError) as exc:
        write_atomic(conflict_path(note), new_note(front, text).encode())
        if isinstance(exc, BrokenNote):
            raise
        raise BrokenNote("The note is not saved as UTF-8 text.") from exc
    if merged != old:
        write_atomic(note, merged)


def note_name(item: ArchiveItem) -> str:
    """Notes are named after their media file."""
    return f"{PurePosixPath(item.rel_path).stem}.md"


def note_rel_path(name: str) -> str:
    return f"{VAULT_NAME}/{name}"
