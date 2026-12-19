"""Step -> coin conversion (blueprint section 3).

Coins are always derived from the cumulative daily total so that splitting a day's steps across
many syncs yields exactly the same coins as one big sync.
"""
from fractions import Fraction

from app.config import get_settings


def _exact(rate: float) -> Fraction:
    # Go through str() so 0.5 / 0.25 / 0.1 become exact rationals rather than binary floats.
    return Fraction(str(rate))


def coins_for_total(total_steps: int) -> int:
    """floor(min(t, cap) * rate + max(t - cap, 0) * rate_after_cap), computed exactly."""
    if total_steps < 0:
        raise ValueError("total_steps must be non-negative")
    s = get_settings()
    cap = s.daily_soft_cap_steps
    before = min(total_steps, cap)
    after = max(total_steps - cap, 0)
    value = before * _exact(s.coins_per_step) + after * _exact(s.coins_per_step_after_cap)
    return value.numerator // value.denominator
