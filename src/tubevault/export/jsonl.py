"""archive.jsonl, a copy of the archive with one JSON object per line (section 5.3)."""

from __future__ import annotations

import json
import os
from collections.abc import Iterable
from pathlib import Path

from tubevault.domain.models import ArchiveItem, to_iso
from tubevault.infra.files import write_atomic


def to_line(item: ArchiveItem) -> bytes:
    record = {
        "schema_version": 1,
        "id": item.id,
        "video_id": item.video_id,
        "url": item.canonical_url,
        "title": item.title,
        "channel": item.channel,
        "channel_id": item.channel_id,
        "upload_date": item.upload_date.isoformat() if item.upload_date else None,
        "duration_s": item.duration_s,
        "file": item.rel_path,
        "size_bytes": item.size_bytes,
        "sha256": item.sha256,
        "format_key": item.format_key.value,
        "container": item.container.value,
        "loudness": item.loudness.model_dump(mode="json", exclude_none=True)
        if item.loudness
        else None,
        "license_raw": item.license_raw,
        "rights_basis": item.rights_basis.value,
        "rights_evidence": item.rights_evidence,
        "completed_at": to_iso(item.completed_at),
    }
    return json.dumps(record, ensure_ascii=False).encode("utf-8", "replace") + b"\n"


def append(path: Path, item: ArchiveItem) -> None:
    """Add one item. If a crash cut the last line short, start on a fresh one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab+") as handle:
        if handle.tell() > 0:
            handle.seek(-1, os.SEEK_END)
            if handle.read(1) != b"\n":
                handle.write(b"\n")
        handle.write(to_line(item))
        handle.flush()
        os.fsync(handle.fileno())


def rebuild(path: Path, items: Iterable[ArchiveItem]) -> None:
    write_atomic(path, b"".join(to_line(item) for item in items))


def is_complete(path: Path, ids: set[str]) -> bool:
    """Whether the file lists exactly these items, once each, with no damaged line."""
    try:
        lines = path.read_bytes().splitlines()
    except FileNotFoundError:
        return not ids
    found: list[str] = []
    for line in lines:
        try:
            found.append(json.loads(line)["id"])
        except (ValueError, KeyError, TypeError):
            return False
    return len(found) == len(ids) and set(found) == ids
