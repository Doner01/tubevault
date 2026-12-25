"""Starts the window. A second start only brings the first window forward."""

from __future__ import annotations

import hashlib
import sys
from typing import Literal

from pydantic import BaseModel, ValidationError
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox

from tubevault import APP_NAME
from tubevault.engine.service import DatabaseError
from tubevault.engine.startup import open_service

from .i18n import tr
from .main_window import MainWindow
from .tasks import Tasks
from .theme import app_icon, apply

_WAIT_MS = 500


class Message(BaseModel):
    command: Literal["focus"]


def server_name(data_dir: str) -> str:
    return f"tubevault-{hashlib.sha256(data_dir.encode()).hexdigest()[:16]}"


def focus_running(name: str) -> bool:
    """True if another window answered."""
    socket = QLocalSocket()
    socket.connectToServer(name)
    if not socket.waitForConnected(_WAIT_MS):
        return False
    socket.write(Message(command="focus").model_dump_json().encode())
    socket.waitForBytesWritten(_WAIT_MS)
    socket.disconnectFromServer()
    return True


def listen(name: str, window: MainWindow) -> QLocalServer:
    server = QLocalServer(window)
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    QLocalServer.removeServer(name)  # left over after a crash

    def accept() -> None:
        socket = server.nextPendingConnection()

        def read() -> None:
            try:
                Message.model_validate_json(bytes(socket.readAll().data()))
            except ValidationError:
                # Any program of this user can write to the socket. What is not our one
                # message asks for nothing, so it is dropped and the window stays as it is.
                return
            window.showNormal()
            window.raise_()
            window.activateWindow()

        socket.readyRead.connect(read)
        socket.disconnected.connect(socket.deleteLater)
        if socket.bytesAvailable():
            read()

    server.newConnection.connect(accept)
    server.listen(name)
    return server


def run() -> int:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    assert isinstance(app, QApplication)
    app.setApplicationName(APP_NAME)
    apply(app)
    app.setWindowIcon(app_icon())
    try:
        service = open_service()
    except (DatabaseError, OSError) as exc:
        QMessageBox.critical(None, APP_NAME, tr("TubeVault can't start: {}").format(exc))
        return 1
    try:
        name = server_name(str(service.paths.data_dir))
        if focus_running(name):
            return 0
        window = MainWindow(service, Tasks())
        server = listen(name, window)
        # If the command line runs the queue, this window still shows it and adds to it,
        # and runs it once the command line has ended.
        window.run_queue()
        window.start()
        window.show()
        if service.corrupt_settings_copy is not None:
            window.toast.show_message(
                tr("The settings file was damaged, so the defaults are used. It is kept as {}")
                .format(service.corrupt_settings_copy)
            )  # fmt: skip
        if service.settings.tos_acknowledged_at is None:
            window.show_terms()
        code = app.exec()
        server.close()
        window.shutdown()
        return code
    finally:
        service.close()
