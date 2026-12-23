from __future__ import annotations

import pytest

from tubevault.domain.models import RightsBasis
from tubevault.domain.rights import RightsRejected, confirm_rights, decide_rights

CC = "Creative Commons Attribution license (reuse allowed)"
MINE = "UC" + "a" * 22
OTHER = "UC" + "b" * 22


def test_own_channel_wins() -> None:
    decision = decide_rights(license_raw=CC, channel_id=MINE, own_channel_ids=[MINE])
    assert (decision.basis, decision.evidence) == (RightsBasis.OWN_UPLOAD, MINE)


@pytest.mark.parametrize("license_raw", [CC, CC.upper(), CC.lower()])
def test_creative_commons_is_found_in_any_case(license_raw: str) -> None:
    decision = decide_rights(license_raw=license_raw, channel_id=OTHER, own_channel_ids=[MINE])
    assert decision.basis is RightsBasis.CREATIVE_COMMONS


def test_public_domain_needs_a_reason() -> None:
    decision = decide_rights(
        license_raw=None, channel_id=OTHER, own_channel_ids=[], public_domain_reason=" NASA film "
    )
    assert (decision.basis, decision.evidence) == (RightsBasis.PUBLIC_DOMAIN, "NASA film")


@pytest.mark.parametrize(
    "license_raw", [None, "", "  ", "Standard YouTube License", "Public Domain"]
)
@pytest.mark.parametrize("reason", [None, "", "   "])
def test_anything_else_is_not_permitted(license_raw: str | None, reason: str | None) -> None:
    decision = decide_rights(
        license_raw=license_raw,
        channel_id=OTHER,
        own_channel_ids=[MINE],
        public_domain_reason=reason,
    )
    assert not decision.permitted
    assert decision.explanation


def test_a_missing_channel_is_never_yours() -> None:
    assert not decide_rights(license_raw=None, channel_id=None, own_channel_ids=[MINE]).permitted
    assert not decide_rights(license_raw=None, channel_id="", own_channel_ids=[""]).permitted


@pytest.mark.parametrize(
    ("basis", "evidence"),
    [
        (RightsBasis.OWN_UPLOAD, "trust me"),
        (RightsBasis.CREATIVE_COMMONS, "trust me"),
        (RightsBasis.PUBLIC_DOMAIN, None),
        (RightsBasis.PUBLIC_DOMAIN, "  "),
    ],
)
def test_review_rejects_unsupported_claims(basis: RightsBasis, evidence: str | None) -> None:
    with pytest.raises(RightsRejected):
        confirm_rights(
            basis,
            evidence,
            license_raw="Standard YouTube License",
            channel_id=OTHER,
            own_channel_ids=[MINE],
        )


@pytest.mark.parametrize(
    ("basis", "evidence", "stored"),
    [
        (RightsBasis.OWN_UPLOAD, None, MINE),
        (RightsBasis.CREATIVE_COMMONS, None, None),
        (RightsBasis.PUBLIC_DOMAIN, " 1920s film ", "1920s film"),
    ],
)
def test_review_accepts_supported_claims(
    basis: RightsBasis, evidence: str | None, stored: str | None
) -> None:
    decision = confirm_rights(
        basis, evidence, license_raw=CC, channel_id=MINE, own_channel_ids=[MINE]
    )
    assert (decision.basis, decision.evidence) == (basis, stored)
