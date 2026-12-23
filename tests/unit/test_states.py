from __future__ import annotations

import itertools

import pytest

from tubevault.domain.models import JobState
from tubevault.domain.states import InvalidTransition, retry_target, transition

# Written out by hand from section 5.1, so a slip in the code's own table is caught.
ALLOWED = {
    ("probing", "needs_review"),
    ("probing", "queued"),
    ("probing", "failed"),
    ("probing", "cancelled"),
    ("needs_review", "queued"),
    ("needs_review", "cancelled"),
    ("queued", "running"),
    ("queued", "paused"),
    ("queued", "cancelled"),
    ("running", "completed"),
    ("running", "paused"),
    ("running", "retry_wait"),
    ("running", "failed"),
    ("running", "cancelled"),
    ("paused", "queued"),
    ("paused", "cancelled"),
    ("retry_wait", "queued"),
    ("retry_wait", "paused"),
    ("retry_wait", "cancelled"),
    ("failed", "queued"),
    ("failed", "cancelled"),
}
NEEDS_RIGHTS = {"queued", "running", "completed"}
ALL_PAIRS = list(itertools.product(JobState, JobState))


@pytest.mark.parametrize(("current", "target"), ALL_PAIRS)
def test_every_pair_with_rights(current: JobState, target: JobState) -> None:
    if (current.value, target.value) in ALLOWED:
        assert transition(current, target, has_rights=True) is target
    else:
        with pytest.raises(InvalidTransition):
            transition(current, target, has_rights=True)


@pytest.mark.parametrize(("current", "target"), ALL_PAIRS)
def test_every_pair_without_rights(current: JobState, target: JobState) -> None:
    pair = (current.value, target.value)
    allowed = (pair in ALLOWED and target.value not in NEEDS_RIGHTS) or pair == (
        "failed",
        "probing",
    )
    if allowed:
        assert transition(current, target, has_rights=False) is target
    else:
        with pytest.raises(InvalidTransition):
            transition(current, target, has_rights=False)


def test_only_crash_recovery_requeues_a_running_job() -> None:
    result = transition(JobState.RUNNING, JobState.QUEUED, has_rights=True, crash_recovery=True)
    assert result is JobState.QUEUED


def test_crash_recovery_opens_no_other_step() -> None:
    with pytest.raises(InvalidTransition):
        transition(JobState.COMPLETED, JobState.QUEUED, has_rights=True, crash_recovery=True)


@pytest.mark.parametrize("has_rights", [True, False])
def test_retry_target_is_always_reachable(has_rights: bool) -> None:
    target = retry_target(has_rights=has_rights)
    assert transition(JobState.FAILED, target, has_rights=has_rights) is target
