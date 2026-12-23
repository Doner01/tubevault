from __future__ import annotations

import json
from pathlib import Path

import pytest

from tubevault.domain.models import Container, FormatKey, LoudnessPreset
from tubevault.domain.settings import Settings
from tubevault.infra.paths import AppPaths, default_library_dir
from tubevault.infra.settings_store import SettingsStore


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "config" / "settings.json"


@pytest.fixture
def store(path: Path, tmp_path: Path) -> SettingsStore:
    return SettingsStore(path, tmp_path / "library")


def test_defaults_match_the_spec(store: SettingsStore, tmp_path: Path) -> None:
    loaded = store.load()
    settings = loaded.settings
    assert loaded.corrupt_copy is None
    assert settings.library_dir == tmp_path / "library"
    assert settings.default_format is FormatKey.V1080
    assert settings.default_container is Container.MKV
    assert settings.loudness_preset is LoudnessPreset.R128
    assert (settings.max_concurrent, settings.job_gap_seconds) == (1, 10)
    assert settings.disk_reserve_gb == 5
    assert settings.rate_limit_kbps is None
    assert not settings.check_updates
    assert not settings.sim.enabled
    assert settings.tos_acknowledged_at is None


def test_save_then_load(store: SettingsStore, path: Path, tmp_path: Path) -> None:
    settings = Settings.model_validate(
        {
            "library_dir": tmp_path / "Видео",
            "own_channel_ids": ["UC" + "a" * 22, "UC" + "a" * 22],
            "tos_acknowledged_at": "2026-12-22T11:40:00Z",
            "binary_paths": {"deno": tmp_path / "deno"},
            "sim": {"enabled": True, "input_map": {"title": "name", "channel": None}},
        }
    )
    assert len(settings.own_channel_ids) == 1
    store.save(settings)
    assert store.load().settings == settings
    assert [p.name for p in path.parent.iterdir()] == ["settings.json"]


@pytest.mark.parametrize(
    "content",
    [b"", b"{not json", b"[]", b"\xff\xfe", b'{"library_dir": "relative/path"}'],
)
def test_a_corrupt_file_is_set_aside(store: SettingsStore, path: Path, content: bytes) -> None:
    path.parent.mkdir()
    for name in ("settings.json.bad", "settings.json.bad2"):
        path.write_bytes(content)
        loaded = store.load()
        assert loaded.corrupt_copy == path.with_name(name)
        assert loaded.corrupt_copy.read_bytes() == content
        assert loaded.settings == store.load().settings
        assert not path.exists()


@pytest.mark.parametrize(
    "bad",
    [
        {"max_concurrent": 0},
        {"max_concurrent": 4},
        {"default_container": "mp3"},
        {"own_channel_ids": ["@me"]},
        {"disk_reserve_gb": -1},
        {"rate_limit_kbps": 0},
        {"binary_paths": {"python": "/usr/bin/python"}},
        {"sim": {"workflow_id": "../../other"}},
        {"sim": {"input_map": {"rights_evidence": "x"}}},
    ],
)
def test_out_of_range_values_are_refused(tmp_path: Path, bad: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="validation error"):
        Settings.model_validate({"library_dir": tmp_path, **bad})


def test_a_secret_in_the_file_is_never_written_back(
    store: SettingsStore, path: Path, tmp_path: Path
) -> None:
    path.parent.mkdir()
    raw = {"library_dir": str(tmp_path), "sim_api_key": "sk-1", "sim": {"api_key": "sk-2"}}
    path.write_text(json.dumps(raw), encoding="utf-8")
    settings = store.load().settings
    store.save(settings)
    assert "sk-" not in path.read_text(encoding="utf-8")
    assert "sk-" not in repr(settings)


def test_a_failed_save_keeps_the_old_file(
    store: SettingsStore, path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = store.load().settings
    store.save(settings)
    before = path.read_bytes()

    def fail(*_args: object) -> None:
        raise OSError("disk problem")

    monkeypatch.setattr(Path, "replace", fail)
    with pytest.raises(OSError, match="disk problem"):
        store.save(settings.model_copy(update={"max_concurrent": 3}))
    assert path.read_bytes() == before
    assert list(path.parent.iterdir()) == [path]


def test_an_unreadable_file_is_not_treated_as_corrupt(store: SettingsStore, path: Path) -> None:
    path.mkdir(parents=True)  # Opening a folder fails with OSError on every platform.
    with pytest.raises(OSError, match=r"settings\.json"):
        store.load()
    assert path.is_dir()


def test_default_locations() -> None:
    paths = AppPaths.for_user()
    assert paths.settings_file.name == "settings.json"
    assert paths.database_file.parent == paths.data_dir
    assert default_library_dir().parts[-2:] == ("Videos", "TubeVault")
