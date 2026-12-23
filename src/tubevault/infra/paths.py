"""Where TubeVault keeps its own files."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from platformdirs import PlatformDirs

from tubevault import APP_NAME


@dataclass(frozen=True)
class AppPaths:
    config_dir: Path
    data_dir: Path
    cache_dir: Path
    log_dir: Path

    @property
    def settings_file(self) -> Path:
        return self.config_dir / "settings.json"

    @property
    def database_file(self) -> Path:
        return self.data_dir / "tubevault.db"

    @property
    def lock_file(self) -> Path:
        return self.data_dir / "engine.lock"

    @property
    def binaries_dir(self) -> Path:
        return self.data_dir / "bin"

    def job_log(self, job_id: str) -> Path:
        return self.log_dir / "jobs" / f"{job_id}.log"

    @classmethod
    def for_user(cls) -> AppPaths:
        dirs = PlatformDirs(APP_NAME, appauthor=False)
        return cls(
            config_dir=dirs.user_config_path,
            data_dir=dirs.user_data_path,
            cache_dir=dirs.user_cache_path,
            log_dir=dirs.user_log_path,
        )


def default_library_dir() -> Path:
    return Path.home() / "Videos" / APP_NAME
