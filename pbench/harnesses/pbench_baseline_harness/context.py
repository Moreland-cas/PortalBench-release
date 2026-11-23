"""Default harness input serialization and multimodal attachments."""
from pathlib import Path
from pbench.io import to_jsonable
from pbench.io.images import bgr_image_data_url
from pbench.control.perception.rendering import draw_frame_label
from pbench.env.benchmark.boundary import (
    observation_payload as environment_payload, _without_render_geometry, _frame_key,
)

def observation_images(obs):
    """Notebook-referenced RGB frames in memory order, followed by current RGB."""
    frames = {}
    current_key = (obs.life_id, obs.env_step)
    for item in getattr(obs, "memory_images", ()):
        if _frame_key(item) != current_key:
            frames.setdefault(_frame_key(item), {
                "life_id": item["life_id"], "env_step": item["env_step"],
                "game_time_seconds": item.get("game_time_seconds", 0.0),
                "image": item["image"],
                **{key: item[key] for key in ("camera_pose", "note") if key in item}})
    frames[current_key] = {"life_id": obs.life_id, "env_step": obs.env_step,
                           "game_time_seconds": obs.game_time_seconds,
                           "image": obs.image, "perception": obs.perception}
    return tuple(frames.values())


def observation_image_payloads(obs):
    """Render the ordered attachments in memory as (data URL, frame ref) pairs.

    Each frame yields one labeled RGB payload; the annotated semantic view is
    a supervisor-only visualization and never enters the model request.
    Nothing touches the disk: the payloads are encoded straight to JPEG data
    URLs for the model request.
    """
    import cv2

    payloads = []
    current_size = (obs.policy or {}).get("obs_image_size")
    current_key = (obs.life_id, obs.env_step)
    for frame in observation_images(obs):
        image = frame["image"]
        if isinstance(image, (str, Path)) and Path(image).is_file():
            background = cv2.imread(str(image))
        else:
            background = cv2.cvtColor(image, cv2.COLOR_RGB2BGR)
        if background is None:
            raise RuntimeError("cannot read RGB for frame annotation")
        # Resolution policy belongs to the harness. Retained source frames stay
        # untouched; only historical attachments use half the current dimensions.
        target_size = current_size or (background.shape[1], background.shape[0])
        if _frame_key(frame) != current_key:
            target_size = tuple(max(1, int(side) // 2) for side in target_size)
        target_size = tuple(int(side) for side in target_size)
        if (background.shape[1], background.shape[0]) != target_size:
            background = cv2.resize(
                background, target_size, interpolation=cv2.INTER_AREA)
        labeled = draw_frame_label(
            background, life_id=frame["life_id"], env_step=frame["env_step"],
            game_time_seconds=frame.get("game_time_seconds"),
        )
        payloads.append((bgr_image_data_url(labeled),
                         {"life_id": frame["life_id"],
                          "env_step": frame["env_step"]}))
    return tuple(payloads)


def observation_payload(obs):
    payload = environment_payload(obs)
    stable = {}
    for key in ("solution_plan", "layout_3d"):
        if key in payload:
            stable[key] = payload.pop(key)
    memory = getattr(obs, "memory", None)
    if memory is not None:
        stable["memory"] = to_jsonable(memory)
    feedback = getattr(obs, "memory_update_feedback", None)
    if feedback is not None:
        stable["memory_update_feedback"] = to_jsonable(feedback)
    payload["images"] = [{key: item[key] for key in
                           ("life_id", "env_step", "game_time_seconds", "camera_pose", "note")
                          if key in item}
                         for item in observation_images(obs)]
    return {**stable, **payload}


def agent_message_payload(obs):
    """The text payload for model messages, without visualization-only geometry.

    ``bbox_3d_segments`` exists to draw semantic-image wireframes and the
    supervisor overlay; ``observation_payload`` keeps it for those renderers
    and the observation log, while models receive only the 2D box and the
    compact 3D box.
    """
    return _without_render_geometry(observation_payload(obs))
