"""Timed keyboard and mouse control."""

from .executor import InputSequenceResult, TimedInputExecutor
from .sequence import InputSegment, InputSequence

__all__ = ["InputSequenceResult", "TimedInputExecutor", "InputSegment", "InputSequence"]
