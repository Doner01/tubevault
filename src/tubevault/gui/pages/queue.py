from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QInputDialog, QVBoxLayout, QWidget

from tubevault.domain.formats import PRESETS
from tubevault.domain.metadata import VideoMetadata
from tubevault.domain.models import LoudnessPreset
from tubevault.engine.events import QueueState
from tubevault.engine.service import Service

from .. import present
from ..common import Ask, StateStack, ask, plain_label
from ..dialogs import RightsDialog
from ..i18n import tr
from ..job_list import JobList
from ..tasks import Tasks
from ..viewmodels import HealthVM, QueueVM

CONFIRM_CANCEL_BYTES = 100_000_000


class QueuePage(QWidget):
    log_wanted = Signal(str)
    settings_wanted = Signal()

    def __init__(self, service: Service, tasks: Tasks, vm: QueueVM, health: HealthVM) -> None:
        super().__init__()
        self.setObjectName("queuePage")
        self._service, self._tasks, self._vm, self._health = service, tasks, vm, health
        self.confirm: Ask = ask
        self.choose: Callable[[str, list[str]], str | None] = self._choose
        self._busy: set[str] = set()
        self.banner = plain_label(name="queueBanner", wrap=True)
        self.list = JobList(vm, self.act)
        self.stack = StateStack(
            self.list, tr("The queue is empty. Paste a link above to add a video."), vm.refresh
        )
        layout = QVBoxLayout(self)
        layout.addWidget(self.banner)
        layout.addWidget(self.stack, 1)
        vm.reset.connect(self.update_state)
        vm.status_changed.connect(self.update_state)
        self._clock = QTimer(self, interval=1000, timeout=self._tick)
        self._clock.start()
        self.update_state()

    def update_state(self) -> None:
        vm = self._vm
        self.stack.show_state(
            loading=vm.loading, error=vm.failed_to_load, empty=not vm.order
        )
        status = vm.status
        text = "" if status.state is QueueState.READY else status.message
        if status.until:
            text += " " + tr("Continues in {}.").format(
                present.countdown(status.until, datetime.now(UTC))
            )
        self.banner.setText(text)
        self.banner.setVisible(bool(text))

    def _tick(self) -> None:
        self.list.refresh_countdowns()
        if self._vm.status.until:
            self.update_state()

    def act(self, action: str, job_id: str) -> None:
        job = self._vm.jobs.get(job_id)
        if job is None:
            return
        service = self._service
        if action == "pause":
            self._vm.toggle_pause(job_id)
        elif action == "cancel":
            progress = self._vm.progress_of(job_id)
            done = (progress.downloaded_bytes or 0) if progress else 0
            question = tr("{} is already downloaded. Cancel anyway?").format(present.size(done))
            if done <= CONFIRM_CANCEL_BYTES or self.confirm(self, tr("Cancel download"), question):
                self._vm.cancel(job_id)
        elif action == "log":
            self.log_wanted.emit(job_id)
        elif action == "settings":
            self.settings_wanted.emit()
        elif action == "review":
            dialog = RightsDialog(job, self, self.confirm)
            accepted = dialog.exec()
            dialog.deleteLater()
            if accepted and dialog.choice:
                basis, evidence = dialog.choice
                channel = job.channel_id

                def answer() -> None:
                    if basis.value == "own_upload" and channel:
                        service.add_own_channel(channel)
                    service.set_rights(job_id, basis, evidence)

                self._run(job_id, answer)
        elif action == "retry_now":
            self._run(job_id, lambda: service.retry_now(job_id))
        elif action == "retry":
            self._run(job_id, lambda: service.retry(job_id))
        elif action == "no_loudness":
            self._run(job_id, lambda: service.retry(job_id, loudness_preset=LoudnessPreset.OFF))
        elif action == "update":
            self._health.update_ytdlp()
        elif action == "quality":
            self._pick_quality(job_id)

    def _pick_quality(self, job_id: str) -> None:
        """Lists what the video offers. Nothing is substituted without the user choosing it."""
        job = self._vm.jobs[job_id]
        metadata = VideoMetadata.model_validate(job.metadata) if job.metadata else None
        heights = metadata.available_heights if metadata else ()
        offered = [
            p for p in PRESETS.values()
            if p.key is not job.format_key
            and (p.max_height is None or not heights or p.max_height >= min(heights))
        ]  # fmt: skip
        listed = ", ".join(f"{h}p" for h in heights) or tr("unknown")
        picked = self.choose(
            tr("Available heights: {}").format(listed), [p.label for p in offered]
        )
        key = next((p.key for p in offered if p.label == picked), None)
        if key is not None:
            self._run(job_id, lambda: self._service.retry(job_id, format_key=key))

    def _choose(self, label: str, items: list[str]) -> str | None:
        picked, ok = QInputDialog.getItem(self, tr("Choose quality"), label, items, 0, False)
        return picked if ok else None

    def _run(self, job_id: str, work: Callable[[], object]) -> None:
        """A second click while the first is still on its way does nothing."""
        if job_id in self._busy:
            return
        self._busy.add(job_id)

        def done(_: object) -> None:
            self._busy.discard(job_id)
            self._vm.refresh()

        def failed(exc: Exception) -> None:
            self._busy.discard(job_id)
            self._tasks.report(exc)

        self._tasks.run(work, done, failed)
