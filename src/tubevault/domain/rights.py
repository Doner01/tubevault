"""Decides whether a job may download. Anything not clearly permitted needs review.

A rights basis covers copyright only. It says nothing about YouTube's Terms of Service.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass

from .models import RightsBasis

TERMS_URL = "https://www.youtube.com/t/terms"
TERMS_NOTICE = (
    "TubeVault asks for a rights basis for every video. That covers copyright only. "
    "YouTube's Terms of Service separately restrict downloading and automated access unless "
    "the service or YouTube permits it."
)


@dataclass(frozen=True)
class RightsDecision:
    basis: RightsBasis | None
    evidence: str | None
    explanation: str

    @property
    def permitted(self) -> bool:
        return self.basis is not None


class RightsRejected(ValueError):
    """The declared rights basis is not supported by the facts."""


def is_creative_commons(license_raw: str | None) -> bool:
    return license_raw is not None and "creative commons" in license_raw.casefold()


def decide_rights(
    *,
    license_raw: str | None,
    channel_id: str | None,
    own_channel_ids: Collection[str],
    public_domain_reason: str | None = None,
) -> RightsDecision:
    """Pick the rights basis from metadata, then from the user's declaration."""
    if channel_id and channel_id in own_channel_ids:
        return RightsDecision(RightsBasis.OWN_UPLOAD, channel_id, "Uploaded by your channel.")
    if is_creative_commons(license_raw):
        return RightsDecision(
            RightsBasis.CREATIVE_COMMONS, None, "YouTube lists a Creative Commons license."
        )
    reason = (public_domain_reason or "").strip()
    if reason:
        return RightsDecision(
            RightsBasis.PUBLIC_DOMAIN, reason, "You declared this video public domain."
        )
    if not (license_raw or "").strip():
        return RightsDecision(None, None, "YouTube lists no license, so the rights are unknown.")
    return RightsDecision(None, None, "The listed license does not permit downloading.")


def confirm_rights(
    basis: RightsBasis,
    evidence: str | None,
    *,
    license_raw: str | None,
    channel_id: str | None,
    own_channel_ids: Collection[str],
) -> RightsDecision:
    """Check a basis the user chose in the review step, or raise RightsRejected."""
    if basis is RightsBasis.OWN_UPLOAD:
        if not channel_id or channel_id not in own_channel_ids:
            raise RightsRejected("Add this video's channel to your channels first.")
        return RightsDecision(basis, channel_id, "Uploaded by your channel.")
    if basis is RightsBasis.CREATIVE_COMMONS:
        if not is_creative_commons(license_raw):
            raise RightsRejected("YouTube does not list a Creative Commons license here.")
        return RightsDecision(basis, None, "YouTube lists a Creative Commons license.")
    reason = (evidence or "").strip()
    if not reason:
        raise RightsRejected("Enter why this video is in the public domain, or a source.")
    return RightsDecision(basis, reason, "You declared this video public domain.")


def attribution_text(
    title: str, channel: str | None, url: str, basis: RightsBasis, *, source: str | None = None
) -> str:
    """The credit line. CC BY requires one. source replaces the bare link, for Markdown."""
    ending = ", licensed under CC BY." if basis is RightsBasis.CREATIVE_COMMONS else "."
    return f'"{title}" by {channel or "an unknown channel"}, {source or url}{ending}'
