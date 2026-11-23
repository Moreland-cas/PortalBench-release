"""Join audit records by frame identity, preserving retries and memory commits."""
from __future__ import annotations

from bisect import bisect_right
import json
from pathlib import Path

from .index import read_json


def frame_key(record):
    ref = record.get("frame_ref") or record
    if ref.get("life_id") is not None and ref.get("env_step") is not None:
        return ref["life_id"], ref["env_step"]
    return None


def parse_output(response):
    text = response.get("raw_text", "")
    if not isinstance(text, str):
        return {}
    text = text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        text = "\n".join(lines[1:-1])
    try:
        value = json.loads(text)
        return value if isinstance(value, dict) else {}
    except ValueError:
        return {}


def load_trajectory(directory: Path, row: dict) -> dict:
    frames, by_ref, warnings = [], {}, []
    start, end, model_config = {}, {}, {}
    memory = None  # None means unavailable; it is not an invented empty notebook.
    call_count, call_frames = 0, {}
    with (directory / "decisions.jsonl").open(encoding="utf-8") as stream:
        for line_no, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
                if not isinstance(record, dict):
                    raise ValueError("log record is not an object")
            except ValueError as exc:
                warnings.append(f"decisions.jsonl:{line_no}: {exc}")
                continue
            kind = record.get("type")
            if kind == "run_start":
                start = record
                if record.get("memory_budget", {}).get("enabled"):
                    memory = {"text": "", "images": []}
                continue
            if kind == "run_end":
                end = record
                continue
            if kind == "model_config":
                model_config = record
                continue
            if kind == "observation":
                key = frame_key(record)
                # Re-observing an unchanged frame must not erase earlier attempts.
                if key in by_ref:
                    by_ref[key]["reobservations"].append(record)
                    continue
                frame = {"index": len(frames), "ref": {"life_id": record.get("life_id"), "env_step": record.get("env_step")},
                         "time": record.get("game_time_seconds"), "observation": record,
                         "memory_in": record.get("memory", memory), "memory_out": record.get("memory", memory),
                         "memory_updates": [], "responses": [], "actions": [], "results": [],
                         "errors": [], "events": [], "reobservations": [], "calls_before": call_count}
                frames.append(frame)
                by_ref[key] = frame
                continue
            key = frame_key(record)
            frame = by_ref.get(key) if key is not None else (frames[-1] if frames else None)
            if frame is None:
                warnings.append(f"Unattributed log record at line {line_no}: {kind}")
                continue
            if kind == "model_response":
                frame["responses"].append(record)
                if record.get("response_complete", True):
                    call_count += 1
                    call_frames[call_count] = frame["index"]
            elif kind == "memory_update":
                frame["memory_updates"].append(record)
                if "memory" in record:
                    memory = record["memory"]
                    frame["memory_out"] = memory
            elif kind == "agent_action":
                frame["actions"].append(record)
            elif kind == "action_result":
                frame["results"].append(record)
            elif "error" in str(kind) or kind in {"model_retry", "model_refusal"}:
                frame["errors"].append(record)

    for frame in frames:
        outputs = [parse_output(r) for r in frame["responses"]]
        frame["output"] = next((o for o in reversed(outputs) if o), {})
        frame["has_decision"] = bool(frame["responses"] or frame["actions"] or frame["errors"])
        frame["flags"] = []
        if frame["errors"] or any(a.get("parse_error") for a in frame["actions"]):
            frame["flags"].append("error")
        if any((m.get("report", {}).get("errors") or m.get("report", {}).get("warnings")
                or m.get("report", {}).get("dropped_images") or m.get("report", {}).get("text_truncated_chars"))
               for m in frame["memory_updates"]):
            frame["flags"].append("memory")
        if any(item.get("rejected") or item.get("ok") is False
               for r in frame["results"] for item in (r.get("result") if isinstance(r.get("result"), list) else [r.get("result") or {}])
               if isinstance(item, dict)):
            frame["flags"].append("failure")
        usages = [r.get("usage") or {} for r in frame["responses"]]
        costs = [u.get("cost") for u in usages]
        frame["usage"] = {
            "calls": len(frame["responses"]),
            "api_seconds": sum(r.get("api_seconds") or 0 for r in [*frame["responses"], *frame["errors"]] if r.get("type") in {"model_response", "model_error"}),
            "prompt_tokens": sum(u["prompt_tokens"] for u in usages) if usages and all(u.get("prompt_tokens") is not None for u in usages) else None,
            "completion_tokens": sum(u["completion_tokens"] for u in usages) if usages and all(u.get("completion_tokens") is not None for u in usages) else None,
            "cost": sum(costs) if costs and all(isinstance(c, (float, int)) for c in costs) and not any(e.get("type") == "model_error" and not e.get("response_complete") for e in frame["errors"]) else None,
        }

    events, curve, milestones = [], [], []
    progress = {"prefix": None, "total": None}
    coverage = {}
    session_path = directory / "events.json"
    session_raw = read_json(session_path)
    try:
        from pbench.eval.session_loader import build_eval_context
        from pbench.eval.events import iter_events, iter_progress_observations
        from pbench.eval.metrics.progress import compute_progress_metrics
        from pbench.eval.metrics.information import compute_information_timeline
        from pbench.eval.completion import validate_completion_consistency
        ctx = build_eval_context(session_path=session_path)
        metrics = compute_progress_metrics(ctx)
        coverage = compute_information_timeline(ctx)
        for kind, series in coverage.items():
            if series["untimed_hit_count"]:
                warnings.append(f"{kind}: {series['untimed_hit_count']} hits have no known first-hit time; the curve shows the timed coverage lower bound, while the final rate retains the actual count.")
        progress = {"prefix": metrics.values["progress/max_prefix"], "total": metrics.metadata["progress/total"]}
        try:
            warnings.extend(w.get("message", str(w)) for w in validate_completion_consistency(ctx))
        except ValueError as exc:
            warnings.append(str(exc))
        warnings.extend(f"{key}: {value}" for key, value in metrics.diagnostics.items() if value)
        ranks = {(e.life_id, e.event_idx): rank for _, rank, e in iter_progress_observations(ctx.session, ctx.map_spec)}
        spec_progress = (ctx.map_spec or {}).get("progress", [])
        milestones = [{"rank": i + 1, "id": p.get("id", p.get("index")),
                       "label": p.get("description", p.get("name", p.get("predicate", f"Milestone {i + 1}")))}
                      for i, p in enumerate(spec_progress)]
        best, terminal_seen = 0, False
        accepted_events = list(iter_events(ctx.session))
        for life in ctx.session.lives:
            if terminal_seen:
                break
            current = 0
            curve.append({"time": life.global_start, "life": life.life_id, "current": 0, "best": best})
            for event in (e for e in accepted_events if e.life_id == life.life_id):
                rank = ranks.get((event.life_id, event.event_idx))
                if rank is not None:
                    current, best = max(current, rank), max(best, rank)
                    curve.append({"time": event.global_time, "life": event.life_id, "current": current, "best": best})
                events.append({"type": event.event_type, "time": event.global_time, "life": event.life_id,
                               "event_idx": event.event_idx, "rank": rank, "raw": event.event})
                terminal_seen = terminal_seen or event.event_type == "task_terminal"
    except (ValueError, OSError, KeyError, TypeError) as exc:
        warnings.append(f"Event evaluation unavailable: {exc}")

    times = [(f["time"], f["index"]) for f in frames if isinstance(f["time"], (float, int))]
    times.sort()
    for event in events:
        index = call_frames.get(event["raw"].get("completed_model_calls"))
        event["attribution"] = "completed_model_calls"
        if index is not None and frames[index]["ref"]["life_id"] != event["life"]:
            index = None
        if index is None and event["time"] is not None and times:
            life_times = [(t, i) for t, i in times if frames[i]["ref"]["life_id"] == event["life"]]
            if life_times:
                pos = max(0, bisect_right([t for t, _ in life_times], event["time"]) - 1)
                index = life_times[pos][1]
            event["attribution"] = "nearest_observation_time"
        event["frame"] = index
        if index is not None:
            frames[index]["events"].append(event)
            flag = "milestone" if event["rank"] is not None else event["type"]
            if flag in {"milestone", "death", "task_terminal", "map_complete"} and flag not in frames[index]["flags"]:
                frames[index]["flags"].append(flag)

    # Input progress excludes future action effects; the event strip shows those separately.
    event_frames = {(e["life"], e["event_idx"]): e["frame"] for e in events}
    for series in coverage.values():
        for point in series["points"]:
            point["frame"] = event_frames.get((point["life"], point["event_idx"]))
    for frame in frames:
        relevant = [p for p in curve if p["time"] is not None and frame["time"] is not None and p["time"] <= frame["time"]]
        life_progress = [p for p in relevant if p["life"] == frame["ref"]["life_id"]]
        frame["progress"] = {
            "current": life_progress[-1]["current"] if life_progress else (None if progress["total"] is None else 0),
            "best": max((p["best"] for p in relevant), default=0) if progress["total"] is not None else None,
        }
        frame["next"] = frame["index"] + 1 if frame["index"] + 1 < len(frames) else None
        frame["coverage"] = {}
        for kind, series in coverage.items():
            arrived = [p for p in series["points"] if frame["time"] is not None and p["time"] <= frame["time"]]
            frame["coverage"][kind] = arrived[-1] if arrived else {"count": None, "rate": None}
    summary = {**row, "progress_prefix": progress["prefix"], "progress_total": progress["total"],
               "decisions": sum(f["has_decision"] for f in frames), "model_calls": call_count,
               "game_seconds": end.get("game_time_seconds", row.get("game_seconds")),
               "wall_seconds": end.get("wall_elapsed_seconds", row.get("wall_seconds")),
               "api_seconds": end.get("model_api_seconds", row.get("api_seconds")),
               "status": end.get("status", row.get("status")), "stop_reason": end.get("stop_reason"),
               "lives": len(session_raw.get("lives", [])) or None}
    if summary.get("cost") is None:
        costs = [f["usage"]["cost"] for f in frames if f["responses"]]
        summary["cost"] = sum(costs) if costs and all(c is not None for c in costs) else None
    return {"summary": summary, "frames": frames, "events": events, "curve": curve,
            "milestones": milestones, "coverage": coverage, "warnings": warnings, "run_start": start, "run_end": end,
            "model_config": model_config, "manifest": read_json(directory / "manifest.json")}


def image_path(directory: Path, frame: dict) -> Path:
    """Only serve archived image files contained in the selected attempt."""
    ref = frame["ref"]
    saved = frame["observation"].get("obs_path")
    candidate = directory / saved if saved else directory / "rgb_images" / f"life{ref['life_id']:03d}_step{ref['env_step']:06d}.jpg"
    resolved = candidate.resolve()
    if not resolved.is_relative_to(directory.resolve()) or resolved.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
        raise ValueError("Image reference is outside the selected run")
    return resolved


def render_image(directory: Path, trajectory: dict, index: int, mode: str, historical=False) -> tuple[bytes, str]:
    frame = trajectory["frames"][index]
    path = image_path(directory, frame)
    if mode == "raw":
        import mimetypes
        return path.read_bytes(), mimetypes.guess_type(path.name)[0] or "image/jpeg"
    import cv2
    from pbench.control.perception.rendering import draw_frame_label, draw_perception_bboxes, frame_label_bounds, ANNOTATION_REFERENCE_HEIGHT
    background = cv2.imread(str(path))
    if background is None:
        raise FileNotFoundError(path)
    if mode == "model":
        policy = trajectory["run_start"].get("observation_policy", {})
        size = policy.get("obs_image_size") or [background.shape[1], background.shape[0]]
        if historical:
            size = [max(1, n // 2) for n in size]
        background = cv2.resize(background, tuple(size), interpolation=cv2.INTER_AREA)
    if mode == "overlay":
        perception = frame["observation"].get("perception")
        if not perception:
            raise FileNotFoundError("No public perception recorded for this frame")
        reserved = (frame_label_bounds((background.shape[1], background.shape[0]), **frame["ref"], game_time_seconds=frame["time"]),)
        background = draw_perception_bboxes(perception, background, reserved_label_regions=reserved,
                                            annotation_scale=background.shape[0] / ANNOTATION_REFERENCE_HEIGHT * 2)
    background = draw_frame_label(background, **frame["ref"], game_time_seconds=frame["time"])
    ok, encoded = cv2.imencode(".png", background)
    if not ok:
        raise ValueError("Image encoding failed")
    return encoded.tobytes(), "image/png"
