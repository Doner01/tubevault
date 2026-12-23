from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tubevault.domain.classifier import TEXT_RULES, Evidence, Outcome, OutcomeKind, Tool, classify
from tubevault.domain.errors import POLICIES, ErrorAction, ErrorCode
from tubevault.domain.models import ControlRequest

CASES: list[dict[str, Any]] = json.loads(
    (Path(__file__).parents[1] / "fixtures" / "process_errors.json").read_text(encoding="utf-8")
)
DISK_FULL = ("ERROR: unable to write data: [Errno 28] No space left on device",)


@pytest.mark.parametrize("case", CASES, ids=lambda c: f"{c['tool']}-{c['code']}")
def test_t06_fixture_text_maps_to_its_code(case: dict[str, Any]) -> None:
    noise = ["[youtube] AAAAAAAAAAA: Downloading webpage"] if case["lines"] else []
    outcome = classify(Evidence(Tool(case["tool"]), 1, [*noise, *case["lines"]]))
    assert (outcome.kind, outcome.code) == (OutcomeKind.FAILED, ErrorCode(case["code"]))
    assert outcome.detail is None if not case["lines"] else outcome.detail in case["lines"]


def test_every_text_rule_has_a_fixture() -> None:
    assert {rule.code for rule in TEXT_RULES} <= {ErrorCode(case["code"]) for case in CASES}


@pytest.mark.parametrize("exit_code", [0, 1, -9])
@pytest.mark.parametrize(
    ("intent", "kind"),
    [
        (ControlRequest.PAUSE, OutcomeKind.PAUSED),
        (ControlRequest.CANCEL, OutcomeKind.CANCELLED),
    ],
)
def test_user_intent_comes_first(intent: ControlRequest, kind: OutcomeKind, exit_code: int) -> None:
    evidence = Evidence(Tool.YTDLP, exit_code, DISK_FULL, intent=intent, disk_low=True)
    assert classify(evidence) == Outcome(kind)


def test_disk_state_comes_before_text() -> None:
    lines = ("ERROR: HTTP Error 429: Too Many Requests",)
    assert classify(Evidence(Tool.YTDLP, 1, lines, disk_low=True)).code is ErrorCode.DISK_LOW


def test_text_comes_before_a_clean_exit_code() -> None:
    assert classify(Evidence(Tool.YTDLP, 0, DISK_FULL)).code is ErrorCode.DISK_FULL


@pytest.mark.parametrize("tool", list(Tool))
def test_a_clean_run_succeeds(tool: Tool) -> None:
    assert classify(Evidence(tool, 0, ["done"])) == Outcome(OutcomeKind.SUCCEEDED)


@pytest.mark.parametrize(
    "warning",
    [
        "WARNING: [youtube] AAAAAAAAAAA: n challenge solving failed: Some formats may be missing.",
        "WARNING: [youtube] Some tv client formats have been skipped as they are DRM protected.",
        "WARNING: [youtube] Unable to download API page: HTTP Error 429: Too Many Requests",
    ],
)
def test_a_survived_warning_is_not_blamed(warning: str) -> None:
    assert classify(Evidence(Tool.YTDLP, 0, [warning])).kind is OutcomeKind.SUCCEEDED
    timeout = "ERROR: unable to download video data: The read operation timed out"
    assert classify(Evidence(Tool.YTDLP, 1, [warning, timeout])).code is ErrorCode.NETWORK


def test_every_code_has_a_policy_with_a_next_step() -> None:
    assert set(POLICIES) == set(ErrorCode)
    for policy in POLICIES.values():
        assert policy.message.count(".") >= 2 or ";" in policy.message


# Copied by hand from section 8. "Retry the move 5 times over 10 s" becomes five 2-second waits.
@pytest.mark.parametrize(
    ("code", "action", "delays"),
    [
        ("YTDLP_MISSING", "hold_queue", ()),
        ("YTDLP_BROKEN", "hold_queue", ()),
        ("YTDLP_OUTDATED", "warn", ()),
        ("FFMPEG_MISSING", "hold_queue", ()),
        ("JS_RUNTIME_MISSING", "hold_queue", ()),
        ("CHALLENGE_FAILED", "fail_job", ()),
        ("FORMAT_UNAVAILABLE", "fail_job", ()),
        ("RATE_LIMITED", "pause_queue", (900, 1800, 3600)),
        ("BOT_CHECK", "pause_queue", ()),
        ("ACCESS_RESTRICTED", "fail_job", ()),
        ("VIDEO_UNAVAILABLE", "fail_job", ()),
        ("DRM_PROTECTED", "fail_job", ()),
        ("LIVE_NOT_SUPPORTED", "fail_job", ()),
        ("NETWORK", "retry_job", (10, 60, 300)),
        ("STALLED", "retry_job", (10, 60, 300)),
        ("DISK_LOW", "pause_all_jobs", ()),
        ("DISK_FULL", "pause_all_jobs", ()),
        ("FFMPEG_FAILED", "retry_stage", (0,)),
        ("VERIFY_FAILED", "restart_job", (0,)),
        ("PERMISSION", "retry_move", (2, 2, 2, 2, 2)),
        ("RIGHTS_REQUIRED", "review_rights", ()),
        ("DUPLICATE", "reject", ()),
        ("DB_ERROR", "stop_queue", ()),
        ("UNKNOWN", "retry_job", (10,)),
    ],
)
def test_t06_policies_match_the_spec(code: str, action: str, delays: tuple[int, ...]) -> None:
    policy = POLICIES[ErrorCode(code)]
    assert (policy.action, policy.retry_delays_s) == (ErrorAction(action), delays)
    assert policy.max_retries == len(delays)
