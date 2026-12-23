"""The current settings, kept up to date when another TubeVault process changes them."""

from __future__ import annotations

import logging
import threading
from pathlib import Path

from tubevault.domain.settings import Settings
from tubevault.infra.settings_store import SettingsStore

_log = logging.getLogger(__name__)


class LiveSettings:
    def __init__(self, store: SettingsStore) -> None:
        self._store = store
        self._lock = threading.Lock()
        self._stamp = store.stamp()
        loaded = store.load()
        self._settings = loaded.settings
        self.corrupt_copy: Path | None = loaded.corrupt_copy
        """Where a damaged settings file was moved, so the user can be told."""

    def __call__(self) -> Settings:
        with self._lock:
            return self._settings

    def reload(self, *, library_in_use: bool) -> bool:
        """Read the file again if it changed. The library never moves under a running job."""
        with self._lock:
            try:
                stamp = self._store.stamp()
                if stamp == self._stamp:
                    return False
                loaded = self._store.load()
            except OSError:
                # Another process may be replacing the file right now. Try again next time.
                _log.warning("the settings could not be read again", exc_info=True)
                return False
            if library_in_use and loaded.settings.library_dir != self._settings.library_dir:
                return False
            self._stamp, self._settings = stamp, loaded.settings
            self.corrupt_copy = loaded.corrupt_copy or self.corrupt_copy
            return True

    def save(self, settings: Settings) -> None:
        with self._lock:
            self._store.save(settings)
            self._stamp, self._settings = self._store.stamp(), settings
