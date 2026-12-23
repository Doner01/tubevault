"""Loudness targets and measurements for ffmpeg's loudnorm filter (section 4.6)."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from .models import LoudnessPreset


@dataclass(frozen=True)
class LoudnessTarget:
    integrated: float
    true_peak: float
    loudness_range: float


LOUDNESS_TARGETS: Final[Mapping[LoudnessPreset, LoudnessTarget]] = {
    LoudnessPreset.R128: LoudnessTarget(-23, -1, 11),
    LoudnessPreset.LOUD: LoudnessTarget(-16, -1.5, 11),
}


@dataclass(frozen=True)
class LoudnessMeasurement:
    input_i: float
    input_tp: float
    input_lra: float
    input_thresh: float
    target_offset: float

    @property
    def skip_reason(self) -> str | None:
        """Why the second pass cannot use these values, or None if it can."""
        values = (
            self.input_i,
            self.input_tp,
            self.input_lra,
            self.input_thresh,
            self.target_offset,
        )
        if not all(math.isfinite(value) for value in values):
            return "The audio is silent."
        # loudnorm refuses values outside these limits.
        in_range = (
            -99 <= self.input_i <= 0
            and -99 <= self.input_tp <= 99
            and 0 <= self.input_lra <= 99
            and -99 <= self.input_thresh <= 0
            and -99 <= self.target_offset <= 99
        )
        return None if in_range else "The audio level is outside the range ffmpeg can adjust."
