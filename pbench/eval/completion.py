"""Diagnose exit/progress mismatches and validate terminal transport integrity."""

import logging
import math
from typing import Any

from pbench.eval.events import iter_events, progress_id_to_rank
from pbench.eval.types import EvalContext
from pbench.maps.core.progress import scored_progress
from pbench.maps.core.completion import is_exit_door_pass_event


logger = logging.getLogger(__name__)


class TerminalSettlementError(ValueError):
    """The engine did not confirm an internally consistent terminal snapshot."""


def validate_completion_consistency(ctx: EvalContext) -> list[dict[str, Any]]:
    """Warn about skipped checkpoints without preventing prefix credit.

    New runs end at the atomic terminal snapshot, including same-state progress
    settlement. Legacy runs retain their whole-life check. Never use later
    simulation to repair a terminal prefix or splice milestones across lives.
    """
    diagnostics = []
    id_to_rank = progress_id_to_rank(ctx.map_spec)
    total = len(set(id_to_rank.values()))
    events = list(iter_events(ctx.session))
    terminal = next((item for item in events if item.event_type == "task_terminal"), None)
    signals = [item for item in events if is_exit_door_pass_event(item.event, ctx.map_spec)
               or (item.event_type == "progress" and total
                   and id_to_rank.get(str(item.event.get("progress_id"))) == total)]
    run = ctx.session.raw.get("run", {})
    error = run.get("termination_error")
    if run.get("termination_protocol") == 1 and signals and terminal is None:
        error = error or "missing terminal snapshot"
    if terminal is not None:
        payload = terminal.event
        observed = {str(item.event.get("progress_id")) for item in events
                    if item.life_id == terminal.life_id and item.event_type == "progress"}
        first = signals[0] if signals else None
        reason = ("exit_door" if first and is_exit_door_pass_event(first.event, ctx.map_spec)
                  else "progress")
        if (payload.get("protocol") != 1 or payload.get("map_id") != ctx.session.map_id
                or payload.get("settlement_error") or payload.get("reason") != reason
                or payload.get("progress_total") != len((ctx.map_spec or {}).get("progress", []))
                or set(payload.get("progress_ids", ())) != observed
                or first is None or first.life_id != terminal.life_id
                or first.global_time is None or terminal.global_time is None
                or not math.isclose(first.global_time, terminal.global_time,
                                    rel_tol=1e-5, abs_tol=1e-4)):
            error = error or "invalid terminal snapshot or event stream"
    if error:
        raise TerminalSettlementError(
            f"{ctx.session.path}: terminal_settlement_failed: "
            f"run_id={ctx.session.run_id}, map_id={ctx.session.map_id}: {error}")
    highest_by_life: dict[int, int] = {}
    rank_to_id = {rank: str(item.get("index", item.get("id")))
                  for rank, item in enumerate(scored_progress(ctx.map_spec), 1)}
    for event in events:
        if event.event_type != "progress":
            continue
        rank = id_to_rank.get(str(event.event.get("progress_id")))
        if rank is None:
            continue
        previous = highest_by_life.get(event.life_id, 0)
        skipped = [rank_to_id[i] for i in range(previous + 1, rank)]
        # New runtime logs retain skip provenance even though they emit all
        # credited prefix events before the checkpoint that caused the jump.
        reported = event.event.get("skipped_progress_ids")
        if isinstance(reported, list):
            skipped = list(dict.fromkeys(skipped + [str(value) for value in reported
                           if 0 < id_to_rank.get(str(value), 0) <= rank]))
        if skipped:
            message = (
                f"{ctx.session.path}: progress_checkpoint_skipped: "
                f"run_id={ctx.session.run_id}, map_id={ctx.session.map_id}, "
                f"life_id={event.life_id}, checkpoint_rank={rank}, "
                f"skipped_progress_ids={skipped}; prefix credited at checkpoint arrival."
            )
            diagnostics.append({
                "code": "progress_checkpoint_skipped", "level": "warning",
                "run_id": ctx.session.run_id, "map_id": ctx.session.map_id,
                "life_id": event.life_id, "game_time": event.global_time,
                "checkpoint_rank": rank, "skipped_progress_ids": skipped,
                "message": message,
            })
            logger.warning(message)
        highest_by_life[event.life_id] = max(previous, rank)
    for life in ctx.session.lives:
        life_events = [item for item in events if item.life_id == life.life_id]
        exit_event = next((item for item in life_events
                           if is_exit_door_pass_event(item.event, ctx.map_spec)), None)
        if exit_event is None:
            continue
        observed = {id_to_rank.get(str(item.event.get("progress_id")))
                    for item in life_events if item.event_type == "progress"}
        prefix = max((rank for rank in observed if rank is not None), default=0)
        if total and prefix == total:
            continue
        missing = [str(item.get("id", item.get("index")))
                   for rank, item in enumerate(scored_progress(ctx.map_spec), 1)
                   if rank > prefix]
        message = (
            f"{ctx.session.path}: exit_door_progress_mismatch: "
            f"run_id={ctx.session.run_id}, map_id={ctx.session.map_id}, "
            f"life_id={life.life_id}, exit_game_time={exit_event.global_time}, "
            f"progress={prefix}/{total}, missing_progress_ids={missing}. "
            "Exit door was passed without a final progress event; "
            "full prefix credited at exit arrival."
        )
        diagnostics.append({
            "code": "exit_door_progress_mismatch",
            "level": "warning",
            "run_id": ctx.session.run_id,
            "map_id": ctx.session.map_id,
            "life_id": life.life_id,
            "exit_game_time": exit_event.global_time,
            "progress_prefix": prefix,
            "progress_total": total,
            "missing_progress_ids": missing,
            "message": message,
        })
        logger.warning(message)
    return diagnostics
