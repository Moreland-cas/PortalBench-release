"""Independent, bounded service recovery; never uses the experiment RNG."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import math
import random


RETRY_MULTIPLIERS = (1, 3, 6, 12, 24, 36, 60)
_rng = random.SystemRandom()


def retry_after_seconds(exc):
    """Accept HTTP delta-seconds or HTTP-date, without retaining headers."""
    response = getattr(exc, 'response', None)
    value = getattr(response, 'headers', {}).get('retry-after')
    if value is None:
        return None
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        try:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
            seconds = (date - datetime.now(timezone.utc)).total_seconds()
        except (TypeError, ValueError, OverflowError):
            return None
    return max(0.0, seconds) if math.isfinite(seconds) else None


def retry_delay(index, base_seconds, retry_after=None):
    """5s base gives 5/15/30/60/120/180/300s, each with 0.5–1.5 jitter.

    Explicit larger retry counts stay capped at the last backoff tier. An
    upstream Retry-After is a lower bound, including when local backoff is zero.
    """
    base = base_seconds * RETRY_MULTIPLIERS[min(index, len(RETRY_MULTIPLIERS) - 1)]
    delay = _rng.uniform(0.5 * base, 1.5 * base)
    if retry_after is not None:
        delay = max(delay, retry_after + _rng.uniform(0, min(5.0, max(1.0, base * .1))))
    return delay
