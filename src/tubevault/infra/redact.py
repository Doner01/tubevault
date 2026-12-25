"""Removes secrets and the user's home folder from anything written to a log."""

from __future__ import annotations

import re
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Final

_KEY_HEADER: Final = re.compile(
    r"(x-api-key[\"']?\s*[:=,]\s*)((?:b(?=[\"']))?[\"']?)[^\s\"',}]+", re.IGNORECASE
)
_HIDDEN: Final = "[redacted]"


class Redactor:
    def __init__(self, secrets: Sequence[str] = (), home: Path | None = None) -> None:
        self._lock = threading.Lock()
        self._secrets: list[str] = [secret for secret in dict.fromkeys(secrets) if secret]
        self._home = _home_pattern(Path.home() if home is None else home)

    def add(self, secret: str) -> None:
        """Remember another secret to strip from logs, without exposing it anywhere."""
        if not secret:
            return
        with self._lock:
            if secret not in self._secrets:
                self._secrets.append(secret)

    def __call__(self, text: str) -> str:
        with self._lock:
            secrets = tuple(self._secrets)
        for secret in secrets:
            text = text.replace(secret, _HIDDEN)
        text = _KEY_HEADER.sub(rf"\1\2{_HIDDEN}", text)
        return self._home.sub("~", text) if self._home else text

    def __repr__(self) -> str:
        return "Redactor()"


def _home_pattern(home: Path) -> re.Pattern[str] | None:
    """Match the home folder with either slash, including slashes doubled inside JSON."""
    parts = [part for part in re.split(r"[\\/]+", str(home)) if part]
    if not parts:
        return None
    lead = r"[\\/]+" if str(home)[0] in "\\/" else ""
    body = r"[\\/]+".join(re.escape(part) for part in parts)
    # The lookarounds keep /home/ann from matching inside /home/anna or /backup/home/ann.
    return re.compile(rf"(?<![\w.~-]){lead}{body}(?![\w.-])", re.IGNORECASE)
