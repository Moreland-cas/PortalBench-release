"""Observation image persistence and model image encoding."""
from __future__ import annotations

import base64
import mimetypes
from pathlib import Path
from pbench.profile import profile_section

_IMAGE_PROFILE = profile_section(
    "image",
    fields=frozenset({
        "capture_width", "capture_height",
        "model_jpeg_quality", "obs_jpeg_quality", "annotation_reference_height",
    }),
)
OBS_JPEG_QUALITY = _IMAGE_PROFILE["obs_jpeg_quality"]
MODEL_IMAGE_JPEG_QUALITY = _IMAGE_PROFILE["model_jpeg_quality"]


def observation_frame_stem(life_id: int, env_step: int) -> str:
    """Filename stem shared by the saved frame and its perception sidecar."""
    return f"life{int(life_id):03d}_step{int(env_step):06d}"


def _as_uint8_rgb(obs):
    import numpy as np

    if obs.dtype != np.uint8:
        if obs.max() <= 1.0:
            obs = (obs * 255).astype(np.uint8)
        else:
            obs = obs.astype(np.uint8)
    return obs


def save_obs(obs, images_dir: Path, life_id: int, env_step: int):
    """Save one raw observation frame as JPEG, named by its frame key."""
    try:
        import numpy as np

        if isinstance(obs, np.ndarray):
            images_dir.mkdir(parents=True, exist_ok=True)
            img_path = images_dir / f"{observation_frame_stem(life_id, env_step)}.jpg"
            if img_path.exists():
                # The frame key is unique per observation; a repeat write means
                # the caller reused a key, so keep the first capture.
                return str(img_path)
            rgb = _as_uint8_rgb(obs)
            try:
                import cv2

                cv2.imwrite(str(img_path), cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR),
                            [int(cv2.IMWRITE_JPEG_QUALITY), OBS_JPEG_QUALITY])
            except ImportError:
                from PIL import Image

                Image.fromarray(rgb).save(img_path, format="JPEG",
                                          quality=OBS_JPEG_QUALITY)
            return str(img_path)
    except Exception as e:
        print(f"Warning: Failed to save observation at life {life_id} step {env_step}: {e}")
    return None


def bgr_image_data_url(bgr, *, quality: int = MODEL_IMAGE_JPEG_QUALITY) -> str:
    """Encode one BGR array to a JPEG data URL without touching the disk."""
    import base64

    import cv2

    params = [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)]
    # Full chroma keeps saturated bbox colors and label text crisp.
    sampling_444 = getattr(cv2, "IMWRITE_JPEG_SAMPLING_FACTOR_444", None)
    if sampling_444 is not None:
        params += [int(cv2.IMWRITE_JPEG_SAMPLING_FACTOR), int(sampling_444)]
    ok, buffer = cv2.imencode(".jpg", bgr, params)
    if not ok:
        raise RuntimeError("failed to encode image payload as JPEG")
    encoded = base64.b64encode(buffer.tobytes()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


def local_image_to_data_url(img_path: str) -> str:
    path = Path(img_path)
    if not path.is_file():
        raise FileNotFoundError(f"Image file not found: {img_path}")

    mime_type, _ = mimetypes.guess_type(path.name)
    if mime_type is None:
        mime_type = "application/octet-stream"

    data = base64.b64encode(path.read_bytes()).decode("utf-8")
    return f"data:{mime_type};base64,{data}"
