"""Execute the actual progress scripts in an optional standalone Squirrel VM.

Install squirrel-lang to run this check without a live game.
"""
from pathlib import Path

import pytest


def test_progress_checkpoint_runtime():
    squirrel = pytest.importorskip("squirrel", reason="requires optional squirrel-lang VM")
    root = Path(__file__).resolve().parents[2]
    vm = squirrel.SQVM()
    vm.execute("::printl <- function(value) {};")
    for relative in (
        "vscripts/pbench/task/predicate_expr.nut",
        "vscripts/pbench/task/progress.nut",
        "tests/manual/progress_checkpoints.nut",
        "vscripts/pbench/task/completion.nut",
        "tests/manual/progress_exit_completion.nut",
    ):
        vm.execute((root / relative).read_text(encoding="utf-8"))
