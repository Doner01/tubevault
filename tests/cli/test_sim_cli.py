"""CLI tests for `tubevault sim set-key` and `tubevault sim test`."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from fakes.terminal import Cli
from fakes.world import World
from tubevault.cli.schema import SimTestOut
from tubevault.engine.service import SecretStatus

KEY = "sk-cli-secret-value-456"


@pytest.fixture
def sim_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> Iterator[Cli]:
    world = World(
        tmp_path,
        sim_transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200, json={"data": []}
            )
            if req.method == "GET" and req.headers.get("X-API-Key") == KEY
            else httpx.Response(401)
        ),
    )
    yield Cli(world, capsys, monkeypatch)
    world.close()


def test_sim_set_key_uses_hidden_prompt_and_never_accepts_arg(sim_cli: Cli) -> None:
    arg_refused = sim_cli("sim", "set-key", KEY, answer="y\n", secret=KEY)
    assert arg_refused.code == 2
    assert KEY not in arg_refused.out
    assert KEY not in arg_refused.err

    no_tty = sim_cli("sim", "set-key", secret=KEY)
    assert no_tty.code == 2

    empty = sim_cli("sim", "set-key", answer="y\n", secret="   ")
    assert empty.code == 2

    saved = sim_cli("sim", "set-key", answer="y\n", secret=KEY)
    assert saved.code == 0
    assert "saved in the OS keychain" in saved.err
    assert KEY not in saved.out
    assert KEY not in saved.err
    assert sim_cli.world.secrets.status().source is SecretStatus.KEYCHAIN
    assert sim_cli.world.secrets.get_sim_key() == KEY


def test_sim_set_key_notes_env_precedence(sim_cli: Cli) -> None:
    sim_cli.world.sim_env["SIM_API_KEY"] = "env-key"
    saved = sim_cli("sim", "set-key", answer="y\n", secret=KEY)
    assert saved.code == 0
    assert "takes precedence" in saved.err
    assert KEY not in saved.err


def test_sim_set_key_refuses_unavailable_keychain(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = World(tmp_path, use_keychain=False, use_system_keyring=False)
    try:
        cli = Cli(world, capsys, monkeypatch)
        result = cli("sim", "set-key", answer="y\n", secret=KEY)
        assert result.code == 3
        assert "SIM_API_KEY" in result.err
    finally:
        world.close()


def test_sim_test_read_only_and_json(sim_cli: Cli) -> None:
    missing = sim_cli("sim", "test")
    assert missing.code == 1
    assert "not set" in missing.err

    sim_cli.world.secrets.set_sim_key("wrong-key")
    bad = sim_cli("sim", "test", "--json")
    assert bad.code == 1
    doc = SimTestOut.model_validate_json(bad.out)
    assert not doc.ok
    assert doc.http_status == 401
    assert doc.key_source is SecretStatus.KEYCHAIN
    assert "wrong-key" not in bad.out
    assert "wrong-key" not in bad.err

    sim_cli.world.secrets.set_sim_key(KEY)
    good = sim_cli("sim", "test", "--json")
    assert good.code == 0
    ok_doc = SimTestOut.model_validate_json(good.out)
    assert ok_doc.ok
    assert ok_doc.http_status == 200
    assert KEY not in good.out
    assert KEY not in good.err
