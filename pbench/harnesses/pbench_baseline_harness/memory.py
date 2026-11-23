"""The bounded, model-managed multimodal notebook carried between decisions.

Each decision is stateless: the model sees the current observation plus the
memory it authored in the previous turn, and returns one action together with
the memory the next turn should receive. This module defines the notebook
shape, the budget that bounds its cost, and the deterministic, fail-soft
validation applied to model-authored updates: a malformed or over-budget
memory never voids the action. Invalid structures keep the previous notebook;
over-budget contents are repaired and audited.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

DEFAULT_MEMORY_MAX_CHARS = 4096
DEFAULT_MEMORY_MAX_IMAGES = 5

# Per-image caption cap; notes are grounding hints, not a second notebook.
MAX_NOTE_CHARS = 160


@dataclass(frozen=True)
class MemoryBudget:
    """Hard bounds that keep per-decision context cost constant."""

    enabled: bool = True
    max_chars: int = DEFAULT_MEMORY_MAX_CHARS
    max_images: int = DEFAULT_MEMORY_MAX_IMAGES

    def __post_init__(self):
        for name in ("max_chars", "max_images"):
            if type(getattr(self, name)) is not int or getattr(self, name) < 0:
                raise ValueError(f"memory_{name} must be a non-negative integer")


@dataclass(frozen=True)
class AgentMemory:
    """One validated notebook: free text plus ordered RGB frame references."""

    text: str = ""
    images: tuple[Mapping[str, Any], ...] = ()

    def public_payload(self) -> dict[str, Any] | None:
        """The model-facing JSON, or None when the notebook is empty."""
        if not self.text and not self.images:
            return None
        return {"text": self.text,
                "images": [dict(item) for item in self.images]}


def _valid_int(value: Any) -> bool:
    return type(value) is int and value >= 0


def apply_memory_update(
    previous: AgentMemory,
    update: Any,
    budget: MemoryBudget,
    available_frames: Mapping[tuple[int, int], Any] | set[tuple[int, int]],
) -> tuple[AgentMemory, dict[str, Any]]:
    """Validate one model-authored update; never raise on model output.

    Policy: an omitted, null, or malformed update keeps the previous notebook.
    A structurally valid update replaces it, with text truncated to the char
    budget and images dropped (unknown frames, duplicates, over budget) while
    preserving the model's order. Available frames are only retained memory
    frames plus the current observation, never an archive of all past frames.
    """
    report: dict[str, Any] = {
        "update": "kept_previous", "errors": [], "warnings": [], "text_truncated_chars": 0,
        "dropped_images": [], "text_chars": len(previous.text),
        "image_count": len(previous.images),
    }
    if not budget.enabled:
        report["errors"].append("memory disabled for this run")
        return AgentMemory(), report
    if update is None:
        return previous, report
    if not isinstance(update, Mapping):
        report["errors"].append("memory must be a JSON object or null")
        return previous, report
    unknown = sorted(set(update) - {"text", "images"})
    if unknown:
        report["errors"].append(f"unknown memory fields: {', '.join(unknown)}")
        return previous, report

    text = update.get("text", previous.text)
    if text is None:
        text = ""
    if not isinstance(text, str):
        report["errors"].append("memory.text must be a string")
        return previous, report
    raw_images = update.get("images", previous.images)
    if raw_images is None:
        raw_images = ()
    if isinstance(raw_images, Mapping):
        raw_images = (raw_images,)
    if not isinstance(raw_images, (list, tuple)):
        report["errors"].append("memory.images must be a list")
        return previous, report
    # Validate the replacement before recording any committed repairs.
    for item in raw_images:
        if isinstance(item, Mapping):
            unknown_item = sorted(set(item) - {"life_id", "env_step", "note", "camera_pose"})
            if unknown_item:
                report["errors"].append(
                    f"unknown memory image fields: {', '.join(unknown_item)}; update rejected")
                return previous, report
    if len(text) > budget.max_chars:
        report["text_truncated_chars"] = len(text) - budget.max_chars
        text = text[:budget.max_chars]
    previous_images = {(item["life_id"], item["env_step"]): item for item in previous.images}
    images: list[dict[str, Any]] = []
    seen: set[tuple[int, int]] = set(available_frames)
    for item in raw_images:
        if not isinstance(item, Mapping):
            report["dropped_images"].append({"reason": "entry_not_object", "value": item})
            continue
        if "camera_pose" in item:
            report["warnings"].append("camera_pose ignored; capture-time pose is harness-managed")
        life_id, env_step = item.get("life_id"), item.get("env_step")
        if not _valid_int(life_id) or not _valid_int(env_step):
            report["dropped_images"].append({"reason": "invalid_frame_ref",
                                             "value": dict(item)})
            continue
        key = (life_id, env_step)
        if key not in seen:
            report["dropped_images"].append({"reason": "frame_not_available", **dict(item)})
            continue
        if any((image["life_id"], image["env_step"]) == key for image in images):
            report["dropped_images"].append({"reason": "duplicate_frame_ref", **dict(item)})
            continue
        note = item.get("note", previous_images.get(key, {}).get("note"))
        if note is not None and not isinstance(note, str):
            report["dropped_images"].append({"reason": "note_not_string", **dict(item)})
            continue
        if note is not None and len(note) > MAX_NOTE_CHARS:
            report["warnings"].append(f"note for {life_id}:{env_step} truncated to {MAX_NOTE_CHARS} characters")
            note = note[:MAX_NOTE_CHARS]
        entry = {"life_id": life_id, "env_step": env_step}
        if note:
            entry["note"] = note
        images.append(entry)
    if raw_images and not images and budget.max_images > 0:
        images = [dict(item) for item in previous.images
                  if (item["life_id"], item["env_step"]) in seen]
        report["warnings"].append("all submitted image references invalid; previous images retained")
    over = len(images) - budget.max_images
    if over > 0:
        report["dropped_images"].extend(
            {"reason": "over_budget", **image} for image in images[budget.max_images:])
        images = images[:budget.max_images]

    memory = AgentMemory(text=text, images=tuple(images))
    report.update(update="accepted", text_chars=len(memory.text),
                  image_count=len(memory.images))
    return memory, report


def memory_settings(budget: MemoryBudget) -> dict[str, Any]:
    """The settings fragment injected into agent factories."""
    return {"enabled": budget.enabled, "max_chars": budget.max_chars,
            "max_images": budget.max_images}


@dataclass
class MemoryStats:
    """Run-summary counters for accepted and repaired notebooks."""

    updates: int = 0
    kept: int = 0
    truncated_updates: int = 0
    dropped_images: int = 0

    def observe(self, report: Mapping[str, Any]) -> None:
        if report.get("update") == "accepted":
            self.updates += 1
        else:
            self.kept += 1
        if report.get("update") == "accepted" and report.get("text_truncated_chars"):
            self.truncated_updates += 1
        if report.get("update") == "accepted":
            self.dropped_images += len(report.get("dropped_images", ()))

    def summary(self, memory: AgentMemory, budget: MemoryBudget) -> dict[str, Any]:
        return {"enabled": budget.enabled, "updates": self.updates,
                "kept_previous": self.kept,
                "truncated_updates": self.truncated_updates,
                "dropped_images_total": self.dropped_images,
                "final_text_chars": len(memory.text),
                "final_image_count": len(memory.images)}


__all__ = [
    "AgentMemory",
    "MAX_NOTE_CHARS",
    "MemoryBudget",
    "MemoryStats",
    "apply_memory_update",
    "memory_settings",
]
