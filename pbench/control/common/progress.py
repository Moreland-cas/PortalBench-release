"""Progress over a bounded window, ignoring oscillation and measurement jitter."""

from collections import deque
import math


class ProgressWindow:
    def __init__(self, seconds: float, minimum: float):
        if not math.isfinite(seconds) or seconds <= 0:
            raise ValueError("progress window must be finite and positive")
        if not math.isfinite(minimum) or minimum <= 0:
            raise ValueError("minimum progress must be finite and positive")
        self.seconds = seconds
        self.minimum = minimum
        self.samples = deque()
        self.best = math.inf

    def stalled(self, now: float, error: float) -> bool:
        self.best = min(self.best, error)
        self.samples.append((now, self.best))
        # Retain the sample immediately preceding the window boundary.
        while len(self.samples) > 1 and self.samples[1][0] <= now - self.seconds:
            self.samples.popleft()
        start, previous_best = self.samples[0]
        return (now - start >= self.seconds
                and previous_best - self.best < self.minimum)
