"""Optional OpenCV rendering of already projected instance boxes."""

from __future__ import annotations

import math
from typing import Any, Literal, Sequence
from pbench.control.common.types import InstanceProjectionResult
from pbench.control.common.geometry import Point2, as_image_size
from pbench.profile import profile_value


ANNOTATION_FONT_SCALE = 0.6
# The capture height the annotation sizes above were designed for; resized
# canvases scale glyphs by target_height / this reference so annotations keep
# their relative area regardless of what the pipeline hands the renderer.
ANNOTATION_REFERENCE_HEIGHT = profile_value("image", "annotation_reference_height")


def bbox_color_rgb(label: int) -> tuple[int, int, int]:
    """Shared label palette for JSON and all bbox renderers."""
    return ((0, 255, 0), (255, 255, 0), (0, 255, 255), (255, 0, 255),
            (0, 128, 255), (255, 0, 128), (255, 128, 0), (255, 255, 255))[label % 8]


def _intersection_area(a, b):
    overlap_width = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    overlap_height = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    return overlap_width * overlap_height


def _select_bbox_label_rect(bounds, tag_size, image_size, all_bounds, occupied_labels):
    """Choose an attached label position with deterministic overlap avoidance."""
    left, top, right, bottom = bounds
    tag_width, tag_height = tag_size
    width, height = image_size
    # Three positions are anchored to each corner: one inside the bbox and two
    # immediately outside along the corner's horizontal and vertical edges.
    candidates = (
        # Top-left corner.
        (left, top - tag_height),
        (left - tag_width, top),
        (left, top),
        # Top-right corner.
        (right - tag_width, top - tag_height),
        (right, top),
        (right - tag_width, top),
        # Bottom-left corner.
        (left, bottom),
        (left - tag_width, bottom - tag_height),
        (left, bottom - tag_height),
        # Bottom-right corner.
        (right - tag_width, bottom),
        (right, bottom - tag_height),
        (right - tag_width, bottom - tag_height),
    )

    def score(candidate):
        x, y = candidate
        rect = (x, y, x + tag_width, y + tag_height)
        overflow = (max(0, -x) + max(0, -y)
                    + max(0, rect[2] - width) + max(0, rect[3] - height))
        label_overlap = sum(_intersection_area(rect, other) for other in occupied_labels)
        other_bounds = list(all_bounds)
        other_bounds.remove(bounds)
        bbox_overlap = sum(_intersection_area(rect, other) for other in other_bounds)
        own_overlap = _intersection_area(rect, bounds)
        return (overflow > 0, label_overlap, bbox_overlap, own_overlap)

    tag_x, tag_y = min(candidates, key=score)
    tag_x = min(max(0, tag_x), max(0, width - tag_width))
    tag_y = min(max(0, tag_y), max(0, height - tag_height))
    return tag_x, tag_y, tag_x + tag_width, tag_y + tag_height


# The frame label occupies a fixed top-left band -- a set fraction of the
# image width and height -- so its footprint and occlusion are identical at
# every model image size; glyphs scale to the largest size that fits inside
# the band, keeping the text readable on small canvases too.
FRAME_LABEL_WIDTH_FRACTION = 0.40
FRAME_LABEL_HEIGHT_FRACTION = 0.12


def _frame_label_layout(image_size, *, life_id, env_step,
                        game_time_seconds: float | None = None):
    import cv2

    width, height = image_size
    if game_time_seconds is not None and not (
            isinstance(game_time_seconds, (int, float))
            and math.isfinite(game_time_seconds)):
        raise ValueError("game_time_seconds must be a finite number or None")
    label = f"life:{life_id} | step:{env_step}"
    if game_time_seconds is not None:
        label += f" | t:{float(game_time_seconds):.1f}s"
    band_width = min(width, max(1, round(FRAME_LABEL_WIDTH_FRACTION * width)))
    band_height = min(height, max(1, round(FRAME_LABEL_HEIGHT_FRACTION * height)))
    pad = max(1, round(band_height * 0.10))
    avail_width = max(1, band_width - 2 * pad)
    font = cv2.FONT_HERSHEY_SIMPLEX
    (unit_width, unit_height), unit_baseline = cv2.getTextSize(label, font, 1.0, 1)
    # Glyphs size to the width fit; the height cap allows a single pad of
    # slack so shortening the band trims empty space instead of the text.
    # max(1, ...) divisors keep the fit factors well-defined when a tiny
    # canvas quantizes the unit glyph size to zero.
    scale = min(avail_width / max(1, unit_width),
                max(1, band_height - pad) / max(1, unit_height + unit_baseline))
    thickness = max(1, round(unit_height * scale / 8))
    (text_width, text_height), baseline = cv2.getTextSize(
        label, font, scale, thickness)
    if text_width + thickness > avail_width:
        # Heavier strokes widen the text beyond the thin-stroke fit and
        # overhang the measured box at the ends; shrink so the painted
        # glyphs stay inside the band.
        scale *= avail_width / (text_width + thickness)
        (text_width, text_height), baseline = cv2.getTextSize(
            label, font, scale, thickness)
    bounds = (0, 0, band_width, band_height)
    return label, font, scale, thickness, baseline, text_height, pad, bounds


def frame_label_bounds(image_size, *, life_id: int, env_step: int,
                       game_time_seconds: float | None = None):
    """Return the half-open image rectangle occupied by the frame label."""
    width, height = as_image_size(image_size)
    return _frame_label_layout(
        (width, height), life_id=life_id, env_step=env_step,
        game_time_seconds=game_time_seconds,
    )[-1]


def draw_frame_label(
    background_bgr,
    *,
    life_id: int,
    env_step: int,
    game_time_seconds: float | None = None,
):
    """Label a copy without changing image dimensions or coordinate mapping."""
    import cv2

    canvas = background_bgr.copy()
    height, width = canvas.shape[:2]
    (label, font, scale, thickness, baseline, text_height, pad,
     bounds) = _frame_label_layout(
        (width, height), life_id=life_id, env_step=env_step,
        game_time_seconds=game_time_seconds,
    )
    cv2.rectangle(canvas, (bounds[0], bounds[1]),
                  (bounds[2] - 1, bounds[3] - 1), (0, 0, 0), -1)
    # Vertically center the glyph block inside the fixed band.
    origin_y = bounds[1] + (bounds[3] - bounds[1] - text_height - baseline) // 2 + text_height
    cv2.putText(canvas, label, (bounds[0] + pad, origin_y), font, scale,
                (255, 255, 255), thickness, cv2.LINE_AA)
    return canvas


def draw_perception_bboxes(
    perception,
    background_bgr,
    *,
    reserved_label_regions=(),
    draw_bbox_type: Literal["2d", "3d"] = "2d",
    annotation_scale: float = 1.0,
):
    """Render public perception labels without private engine metadata."""
    from pbench.control.common.types import ProjectedInstance
    external = perception.get("exteroception", perception)
    instances = tuple(ProjectedInstance(
        instance_id=item.get("obj_frame_id", item.get("bbox_label", index)),
        targetname="", segments=tuple(
            tuple(tuple(point) for point in segment)
            for segment in item.get("bbox_3d_segments", ())
        ), bbox_2d=item.get("bbox_2d"),
    ) for index, item in enumerate(external.get("objects", ()), 1))
    canvas = draw_instance_bboxes(
        InstanceProjectionResult(instances=instances, instance_id_to_targetname={}),
        (background_bgr.shape[1], background_bgr.shape[0]),
        background_bgr=background_bgr, draw_bbox_type=draw_bbox_type,
        reserved_label_regions=reserved_label_regions,
        annotation_scale=annotation_scale,
    )
    return canvas


def draw_instance_bboxes(
    result: InstanceProjectionResult,
    image_size: Sequence[int],
    *,
    background_bgr: Any | None = None,
    draw_bbox_type: Literal["2d", "3d"] = "3d",
    line_thickness: int = 2,
    font_scale: float = ANNOTATION_FONT_SCALE,
    reserved_label_regions=(),
    annotation_scale: float = 1.0,
):
    """Draw projected boxes and frame-object indices on a BGR canvas.

    ``draw_bbox_type="2d"`` draws the axis-aligned envelope of every
    projected 3-D bbox. The default ``"3d"`` draws the original projected edges.
    ``annotation_scale`` (target height over the 480px reference) shrinks
    lines, fonts, and tag padding proportionally on resized canvases so
    annotations keep their relative area.

    When ``background_bgr`` is omitted, a black canvas is used.  The
    returned ``numpy.ndarray`` has shape ``(height, width, 3)`` and can be
    saved with ``cv2.imwrite`` or displayed beside the corresponding game
    frame.
    """
    width, height = as_image_size(image_size)
    if draw_bbox_type not in {"2d", "3d"}:
        raise ValueError("draw_bbox_type must be '2d' or '3d'")
    if line_thickness <= 0:
        raise ValueError("line_thickness must be positive")
    if not math.isfinite(font_scale) or font_scale <= 0.0:
        raise ValueError("font_scale must be a finite positive number")
    if not math.isfinite(annotation_scale) or annotation_scale <= 0.0:
        raise ValueError("annotation_scale must be a finite positive number")
    line_thickness = max(1, round(line_thickness * annotation_scale))
    font_scale = font_scale * annotation_scale
    text_thickness = max(1, round(2 * annotation_scale))
    pad_x = max(1, round(4 * annotation_scale))
    pad_y = max(1, round(3 * annotation_scale))

    # Keep OpenCV/Numpy optional for users who only need the JSON geometry.
    import cv2
    import numpy as np

    if background_bgr is None:
        canvas = np.zeros((height, width, 3), dtype=np.uint8)
    else:
        canvas = np.asarray(background_bgr)
        if canvas.shape != (height, width, 3):
            raise ValueError(
                "background_bgr must have shape "
                f"({height}, {width}, 3), got {canvas.shape!r}"
            )
        if canvas.dtype != np.uint8:
            raise ValueError(
                f"background_bgr must have dtype uint8, got {canvas.dtype}"
            )
        canvas = canvas.copy()
    max_coordinate = 1_000_000

    def pixel(point: Point2) -> tuple[int, int]:
        x = round(point[0] * (width - 1))
        y = round(point[1] * (height - 1))
        return (
            max(-max_coordinate, min(max_coordinate, x)),
            max(-max_coordinate, min(max_coordinate, y)),
        )

    render_items = []
    for instance in result.instances:
        color = bbox_color_rgb(instance.instance_id)[::-1]
        visible_points: list[tuple[int, int]] = []
        for endpoint_a, endpoint_b in instance.segments:
            # VScript already clips to the full view frustum.  Keep a
            # screen-rectangle clip here as a rounding-error safeguard.
            visible, clipped_a, clipped_b = cv2.clipLine(
                (0, 0, width, height),
                pixel(endpoint_a),
                pixel(endpoint_b),
            )
            if not visible:
                continue
            visible_points.extend((clipped_a, clipped_b))
            if draw_bbox_type == "3d":
                cv2.line(
                    canvas,
                    clipped_a,
                    clipped_b,
                    color,
                    line_thickness,
                    cv2.LINE_AA,
                )

        if draw_bbox_type == "2d" and instance.bbox_2d is not None:
            x0, y0, x1, y1 = instance.bbox_2d
            visible_points = [pixel((x0, y0)), pixel((x1, y1))]
        if not visible_points:
            continue
        left = min(point[0] for point in visible_points)
        top = min(point[1] for point in visible_points)
        right = max(point[0] for point in visible_points)
        bottom = max(point[1] for point in visible_points)
        if draw_bbox_type == "2d":
            cv2.rectangle(
                canvas,
                (left, top),
                (right, bottom),
                color,
                line_thickness,
                cv2.LINE_AA,
            )
        render_items.append((instance.instance_id, color, (left, top, right, bottom)))

    occupied_labels: list[tuple[int, int, int, int]] = list(reserved_label_regions)
    all_bounds = [bounds for _, _, bounds in render_items]

    for instance_id, color, bounds in render_items:
        left, top, right, bottom = bounds
        label = str(instance_id)
        (text_width, text_height), baseline = cv2.getTextSize(
            label,
            cv2.FONT_HERSHEY_SIMPLEX,
            font_scale,
            text_thickness,
        )
        tag_width = text_width + 2 * pad_x
        tag_height = text_height + baseline + 2 * pad_y
        tag_rect = _select_bbox_label_rect(
            bounds, (tag_width, tag_height), (width, height), all_bounds,
            occupied_labels,
        )
        tag_x, tag_y = tag_rect[:2]
        occupied_labels.append(tag_rect)
        cv2.rectangle(
            canvas,
            (tag_rect[0], tag_rect[1]),
            (tag_rect[2] - 1, tag_rect[3] - 1),
            color,
            -1,
        )
        cv2.putText(
            canvas,
            label,
            (tag_x + pad_x, tag_y + pad_y + text_height),
            cv2.FONT_HERSHEY_SIMPLEX,
            font_scale,
            (0, 0, 0),
            text_thickness,
            cv2.LINE_AA,
        )

    return canvas
