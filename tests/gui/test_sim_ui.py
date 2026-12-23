"""GUI tests for the Sim settings, write-only API key, test button, and outbox UI."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import httpx
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit
from pytestqt.qtbot import QtBot

from fakes.world import NOW, A, World
from tubevault.domain.models import JobState, OutboxState
from tubevault.gui.main_window import SETTINGS, MainWindow
from tubevault.gui.tasks import Done, Tasks
from tubevault.gui.theme import qss

KEY = "sk-gui-secret-12345"


class InlineTasks(Tasks):
    def run(
        self, work: Callable[[], Any], ok: Done | None = None, failed: Done | None = None
    ) -> None:
        try:
            result = work()
        except Exception as exc:  # noqa: BLE001 - matches Tasks
            (failed or self.report)(exc)
        else:
            if ok is not None:
                ok(result)


def _pump() -> None:
    for _ in range(3):
        QApplication.processEvents()


def _open(world: World, qtbot: QtBot) -> MainWindow:
    app = QApplication.instance()
    assert isinstance(app, QApplication)
    app.setStyleSheet(qss())
    window = MainWindow(world.service, InlineTasks())
    qtbot.addWidget(window)
    window.resize(1280, 800)
    window.show()
    window.start()
    window.sidebar.select(SETTINGS)
    _pump()
    return window


def test_sim_key_is_write_only_and_shows_source_labels(tmp_path: Path, qtbot: QtBot) -> None:
    world = World(tmp_path)
    assert world.service.acquire()
    window = _open(world, qtbot)
    try:
        page = window.settings_page
        assert page.sim_key_status.text() == "Not set"
        assert page.sim_key_input.echoMode() is QLineEdit.EchoMode.Password
        assert not page.clear_sim_key_button.isEnabled()
        assert not page.sim_keychain_note.isVisible()

        page.sim_key_input.setText(KEY)
        page.save_sim_key_button.click()
        _pump()
        assert page.sim_key_input.text() == ""
        assert page.sim_key_status.text() == "Saved in keychain"
        assert KEY not in page.sim_key_status.text()
        assert page.clear_sim_key_button.isEnabled()

        world.sim_env["SIM_API_KEY"] = "env-override"
        page.refresh_sim_key()
        _pump()
        assert page.sim_key_status.text() == "From environment"
        assert "env-override" not in page.sim_key_status.text()

        page.clear_sim_key_button.click()
        _pump()
        assert not page.clear_sim_key_button.isEnabled()
    finally:
        window.shutdown()
        world.close()


def test_sim_warns_when_keychain_is_unavailable(tmp_path: Path, qtbot: QtBot) -> None:
    world = World(tmp_path, use_keychain=False, use_system_keyring=False)
    assert world.service.acquire()
    window = _open(world, qtbot)
    try:
        page = window.settings_page
        assert page.sim_keychain_note.isVisible()
        assert "SIM_API_KEY" in page.sim_keychain_note.text()
        assert not page.sim_key_input.isEnabled()
        assert not page.save_sim_key_button.isEnabled()
    finally:
        window.shutdown()
        world.close()


def test_sim_fields_input_map_and_save(tmp_path: Path, qtbot: QtBot) -> None:
    world = World(tmp_path)
    assert world.service.acquire()
    window = _open(world, qtbot)
    try:
        page = window.settings_page
        never_label = page.findChild(QLabel, "simNeverSent")
        assert never_label is not None
        assert "rights_evidence" in never_label.text()
        page.sim_enabled.setChecked(True)
        page.sim_field_checks["channel"].setChecked(False)
        page.sim_field_names["title"].setText("video_title")
        _pump()
        assert "video_title" in page.sim_fields_sent.text()
        assert "channel" not in page.sim_fields_sent.text()
        page.save()
        _pump()
        assert world.service.settings.sim.enabled is True
        assert world.service.settings.sim.input_map == {"title": "video_title", "channel": None}
    finally:
        window.shutdown()
        world.close()


def test_sim_test_button_is_read_only_and_never_executes(tmp_path: Path, qtbot: QtBot) -> None:
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json={"data": []})

    world = World(
        tmp_path, sim_transport=httpx.MockTransport(handler), sim_env={"SIM_API_KEY": KEY}
    )
    assert world.service.acquire()
    window = _open(world, qtbot)
    try:
        page = window.settings_page
        page.test_sim_button.click()
        _pump()
        assert len(seen) == 1
        assert seen[0].method == "GET"
        assert "/execute" not in str(seen[0].url)
        assert page.sim_test_result.property("tone") == "success"
        assert "Connected" in page.sim_test_result.text()
    finally:
        window.shutdown()
        world.close()


def test_sim_outbox_send_again_requires_confirmation(tmp_path: Path, qtbot: QtBot) -> None:
    steps = [
        httpx.Response(409, json={"code": "RUN_ID_CONFLICT"}),
        httpx.Response(404),
        httpx.Response(202),
    ]
    world = World(
        tmp_path,
        sim_transport=httpx.MockTransport(lambda _req: steps.pop(0)),
        sim_env={"SIM_API_KEY": KEY},
    )
    assert world.service.acquire()
    world.configure(tos_acknowledged_at=NOW, sim={"enabled": True})
    job = world.add_ready(A)
    world.run()
    assert world.state(job) is JobState.COMPLETED
    world.tick()
    [entry] = world.service.list_outbox()
    assert entry.state is OutboxState.UNCERTAIN

    window = _open(world, qtbot)
    try:
        page = window.settings_page
        assert page.sim_outbox.count() == 1
        page.sim_outbox.setCurrentRow(0)
        assert page.resend_sim_button.isEnabled()

        prompts: list[str] = []

        def decline(_p: object, _t: str, text: str) -> bool:
            prompts.append(text)
            return False

        def accept(_p: object, _t: str, text: str) -> bool:
            prompts.append(text)
            return True

        page.confirm = decline
        page.resend_sim_button.click()
        _pump()
        assert "twice" in prompts[0]
        assert world.service.list_outbox()[0].state is OutboxState.UNCERTAIN

        page.confirm = accept
        page.resend_sim_button.click()
        _pump()
        assert world.service.list_outbox()[0].state is OutboxState.PENDING
        assert world.service.list_outbox()[0].run_id == entry.run_id
    finally:
        window.shutdown()
        world.close()
