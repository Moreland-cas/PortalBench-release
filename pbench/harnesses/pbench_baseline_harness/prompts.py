"""Composable game knowledge and communication/action protocols for agents."""
from __future__ import annotations

import json
import math

from .policy import PromptPolicy

from pbench.env.benchmark.task import (
    DEFAULT_GOAL, GAME_INTRODUCTION, GAME_ELEMENTS, GAME_MOTION_REFERENCE,
    ENV_PROTOCOL_VERSION,
)

from pbench.harnesses.pbench_baseline_harness.actions import (
    EGOCENTRIC_ACTION_SPECS, MAX_ACTIONS_PER_DECISION, MAX_ROUND_SECONDS, decision_schema,
)
from pbench.control.perception.protocol import (
    all_semantic_classes,
)


# v44: decisions.jsonl gains statuses interrupted/model_call_limit, run_start gains
# max_model_calls, run_end gains model_call_count, and model trace events
# carry per-attempt ids (retry support). Agent-facing prompt unchanged.
# v45: the weighted_cube semantic class subdivides by cube model into
# weighted_cube, reflection_cube, and sphere_cube; segmentation wire items
# gain a model field and events/subgoals carry the refined class.
# v46: linked_portal_door support removed (no map spec uses it); the
# portal_door semantic class leaves the vocabulary.
# v47: the optional extended-control run arm admits the composite catalog
# (pbench.control.extended_control) to model decisions next to the atomic
# catalog; default runs keep the atomic-only protocol of v33+ unchanged.
# v48: the grounded-control arm's catalog is trimmed to nine composites --
# move_towards_for_duration, go_through_portal, the five ID-indexed
# pickup/press/step/place composites, throw, and kill_picked_turret. The
# nearest-* composites, move_forward, shoot_portal_at_image_point,
# go_through_nearest_portal, drop_cube, and execute_input_sequence are no
# longer submittable actions (their controller implementations remain for
# direct manual tooling).
# v49: the observation and decision prompt sections render per enabled run
# flags. The section skeleton (images, action_feedback, decisions, catalog,
# lifecycle) is always present; each channel's bullet appears exactly when
# its observation flag is on, and per-channel sub-features (bbox_3d,
# camera_pose, execution status/detail, walk-grid clauses) drop their
# "only while enabled" hedges in favor of plain presence/absence.
# v50: life ids count from 0 everywhere (record default, observation frames,
# demo segments); the run-lifecycle section states the origin.
# v51: the stair semantic class joins the vocabulary; puzzle-maker stairs
# (func_door, targetname prefix stairs) now carry bboxes in perception.
# v52: the extended-control catalog gains climb_stairs(bbox_label), which
# walks a selected staircase along its long axis from base onto the landing
# past its top face; the game-elements stair entry cross-references it.
# v53: the barrier semantic class joins the vocabulary; thin func_clip_vphysics
# panes (glass or grate, unified) carry bboxes in perception and the agent
# distinguishes the two visually.
# v64: the portal semantic class subdivides by color and link state into
# active_blue_portal, active_orange_portal, inactive_blue_portal, and
# inactive_orange_portal; segmentation wire items gain portal_pair_active
# (both colors placed) alongside the model-borne color. The base portal
# class remains the fallback when the link state is unavailable.
# v54: the extended-control catalog gains go_through_door(bbox_label), which
# walks to the selected test-chamber door's front stand-off and crosses the
# doorway to a landing past the far face; the game-elements door entry
# cross-references it.
# v55: the extended-control catalog gains step_on_faith_plate(bbox_label),
# which walks onto the selected faith plate and is launched; the launch
# carries the player off the walk target, so the composite reports the
# attempt instead of the walk's timeout. The game-elements faith_plate
# entry cross-references it.
# v56: the extended-control catalog gains enter_beam(bbox_label), which
# walks to a stand-off beside the selected tractor beam and walks into its
# axis to be carried. The game-elements tractor_beam entry cross-references
# it and states the leaving rule: carried players can walk out toward the
# beam's outside.
# v57: the game-elements gel entry states the bounce-stop rule -- land while
# holding crouch to absorb a blue-gel rebound -- and the locomotion-dynamics
# crouch sentence states that crouch-walking runs at roughly half the
# standing top speed and every walking-time estimate assumes standing.
# v58: movement rays use the movement-blocking trace:
# grates and light bridges, which a plain engine ray passes through, now
# stop the ray like any wall because they genuinely block the walker.
# v59: the E-tap atom is renamed press_pedestal -> press so it reads as the
# bare-verb twin of pickup/drop while press_pedestal_button stays the
# approach composite; its description now states the tap-only use near an
# already-centered pedestal and that floor buttons never take E.
# v60: approach stages complete on entering a region instead of nearing a
# stand-off point -- the portal's opening side, the door's entry-side band,
# the staircase's start side, the ring around a tractor beam -- so being
# already at the device skips the back-and-forth walk; crossing/entry W
# holds are timed from the live distance; the agent's move_to keeps only
# the image point (stop distance fixed at 48 units).
# v61: move_to turns in place toward the target before stepping off, then
# walks while continuing to steer; pitch is still never adjusted.
# v62: kill_picked_turret no longer swings the turret with throw; it looks
# up at the ceiling, releases the held turret, and levels pitch, letting
# the fall kill it, and its optional direction argument is retired.
# v63: the crouch-walk speed correction: crouched movement is roughly a
# third of the standing top walking speed, so crouched travel takes about
# three times every standing-speed estimate -- not half and twice.
# v65: portal firing gains a held-object precondition: the fire_portal atom
# and the shoot_portal_at_image_point composite are rejected instead of
# firing while a carryable (cube or turret) is held. The catalog's
# fire_portal description states the rejection.
# v66: shoot_portal_at_image_point rejoins the extended-control catalog as
# a grounded composite: both it and aim_at resolve a fixed scene surface
# hit on the decision frame. The world-point shoot_portal_at action is removed.
# v67: the optional layout_3d observation channel publishes layout_3d inside
# perception's exteroception: every scene-model object, unfiltered by
# visibility, keyed by obj_global_id with its compact bbox_3d, plus the head
# pose. Spec active_when gating applies (inactive instances are absent); the
# seen entrance gate does not -- gate-hidden members stay out of the
# projected objects and the identity registry but join the layout.
# checkpoint_volume entries ride the subgoal_hints disclosure as everywhere
# else. The channel requires perception and stable_object_ids.
# v68: hold's keys argument also accepts a forward diagonal spelled as one
# combo item (wa, wd, sa, sd) instead of two single items; validation expands
# combo items to single keys, and the catalog line and one action example now
# spell a diagonal explicitly.
# v69: the subgoal_hints channel is replaced by solution_plan: the map spec's
# natural-language route plan, published as one fixed run-context string with
# every {alias} entity mention followed by its (obj_global_id); the
# parenthesized ID names the same object as in layout_3d, where the class and
# box are read (the object_classes map is gone). plan requires layout_3d;
# checkpoint_volume boxes now ride the plan channel, and the subgoal_hints /
# subgoals config keys are hard errors.
# v70: layout_3d moves out of perception's exteroception into its own
# top-level payload field (live data, listed between perception and
# event_feedback in the current-state group); the supervisor shows it as its
# own block, like plan.
# v71: portal truth is now engine-verified, not presence-inferred. active_*_
# portal / inactive_*_portal classes answer from a func_portal_detector
# probe taken at every pause boundary, so active_* really means the engine
# confirms a linked, traversable pair. Portals the engine no longer counts
# (for example a portal invalidated by its surface moving away) vanish from
# perception and layout_3d entirely -- an absent portal is not evidence
# of anything about visibility. Two new events: portal OnDisappeared (one
# per color, with portal_color, whenever a real portal stops being
# recognized) and the fizzler's OnFizzleAllPortals renaming of OnFizzle.
# v72: the prompt now states the run's three budgets up front (play-time
# seconds, model-call fuse, per-decision action cap) with the run's actual
# numbers, and spells out the clock rule -- with count_agent_time=false the
# world is paused during reasoning, so thinking costs no play time. Facts
# only, no pacing advice: the section informs planning, it does not steer it.
# v73: bilingual authored plans select one language; English terminology is
# shared with the manual, which distinguishes glass barriers from grating.
# v74: official device names include common gel aliases and explicit semantic
# category boundaries; observation class identifiers remain unchanged.
# v75: prompt channels share observation validation, anonymous events have
# their own contract, and examples respect each run's action-list cap.
# v76: correct laser mechanics, clarify sustained and timed effects, and
# always include the device manual; the manual ablation is retired.
# v77: reorganize task, mechanics, and interaction sections; condense
# prose while preserving observation, action, memory, and lifecycle contracts.
# v78: make ordered action lists explicit, show intent-bearing optional
# arguments and composite markers, and distinguish aiming from surface tracing.
# v79: egocentric basic control versus grounded skills. move_to/face_center
# require grounded_control; merge pickup composites; remove throw/world-point
# timed motion; guard use intents; rename turret height-drop skill.
# v80: natural elevator start, public airlock, and door-bounded movement
# with coordinate-free crossing input and a mandatory fresh observation.
# v81: grounded scene-hit aiming, angle targets independent of translation,
# progress watchdogs, 2-degree alignment, and no generic post-action delay.
# v82: consistent public action names for movement, posture, targeting,
# interactions, and traversal; old action names are no longer accepted.
# v83: successful ordinary image navigation, floor-button stepping, and
# pedestal-button pressing finish by leveling pitch.
# v84: approach/movement skills level pitch before starting, after target
# resolution and validation, regardless of held-object state.
# v85: shared camera-frame boxes/body velocity, prior-sighting event filtering,
# 4096/3 memory defaults, dynamic Layout and Solution Assistance disclosure.
# v86: global anonymous event feedback in every track, independent of seen
# and stable object IDs; retain curated engine outputs and the field allowlist.
# v87: visible boxes and body velocity use Source world coordinates; compact
# camera-to-world pose uses camera axes forward/left/up, world +Z up.
# v88: remove the walk-time grid; public object actions use current-visible stable IDs.
# v97: previous-round 1 Hz/action-boundary self-pose trace and actual action times.
# v98: group last_actions/pose_trace in action_feedback; omit derived duration.
# v99: model RGB defaults to native capture resolution (852x480), including memory.
# v100: deduplicate shared geometry, targeting and controller contracts; keep
# the complete device manual, action set, schemas and observation permissions.
# v101: restore obj_frame_id action selectors, rename stable identity to
# obj_global_id, and make whole-list decision-view grounding explicit.
# v103: finish the shared system prompt with an explicit machine-readable
# response contract; no natural-language preamble or trailing commentary.
# v104: group calibrated spatial/motion references separately from action
# input, pause and completion semantics; use explicit eye-height conventions.
# v105: lead with interaction contracts, consolidate run limits and targeting,
# and put the unchanged game and motion references after the action catalog.
# v106: distinguish settled image navigation from moving composite handoffs;
# ordinary doors use entry/exit targets, with a forward hold only at pre-entrance.
# v107: explicit settling per composite stage, 48-unit door waypoints, and
# fixed-duration pre-entrance holds after aiming at the selected instance center.
# v108: portal labels distinguish confirmed presence/link state from unknown;
# confirmed absence is filtered, recent samples are not an exact RGB tick,
# and portal events describe historical transitions rather than current state.
# v109: rename the unconfirmed portal semantic class to uncertain_portal.
AGENT_PROTOCOL_VERSION = ENV_PROTOCOL_VERSION

RESPONSE_FORMAT_CONTRACT = """# Response format

Your entire visible response is consumed by a JSON parser, not shown as chat. Return exactly one JSON object matching the decision format above. The first character must be { and the last character must be }. Put every explanation, plan, and action narration inside the JSON string fields; do not announce actions before the object or add commentary after it. Do not use Markdown code fences."""

_SEMANTIC_CLASSES = ", ".join(sorted(all_semantic_classes()))


OBSERVATION_HEADER = """## Observations

- Images: RGB attachment order is listed in `images`; quantitative perception is in JSON. The top-left black band "life:x | step:y | t:time" is frame metadata, not scene content. {image_order}
- State identity: (life_id, env_step) identifies a state. life_id starts at 0 and changes on death/reset. env_step counts execution rounds across lives: every decision reaching the environment increments it once, even if invalid or containing multiple actions. game_time_seconds is cumulative gameplay time across lives, matching image t and event times. remaining_seconds is the remaining run budget, including model time if charged. remaining_interactions is the action-list submission budget left at observation creation, including the upcoming decision; null means no interaction limit. Rejected submissions count. Internal model calls and transport retries do not consume interactions.
- Fields: JSON lists {context_fields}, then scalars and the image manifest. Only enabled optional fields appear; missing means unavailable information, not absence from the scene."""

OBSERVATION_TAIL = """Raw console telemetry, hidden predicates, and benchmark progress are not agent inputs. Some shootable-plane or angled-panel annotations use authored physical-state proxies because gel coatings or panel states cannot always be read directly. Such annotations represent surface operability/geometry, not a live task-progress feed."""

_EXECUTION_FEEDBACK_CLAUSE = """ and execution with status and detail:
  - rejected: execution never started; detail explains the rejection.
  - error: execution started but failed.
  - skipped: execution never started because the round stopped earlier.
  - completed: the controller finished its planned inputs, not necessarily their intended game effect.
  detail describes inputs delivered or controller checks, not proof of an effect.
  Executed actions carry execution.timing: life_id, start_game_time_seconds, end_game_time_seconds (actual engine time). Missing boundaries mean unavailable telemetry; rejected/skipped actions have no execution interval"""

_BBOX_3D_FIELD = ", and bbox_3d"
_BBOX_3D_SENTENCE = """bbox_3d is a full engine box (including occluded parts), not an exact collision surface or evidence of portal compatibility. center=[x,y,z]; half_axes=[a,b,c] contains three world-space half-edge vectors, not length/width/height scalars. Corners are center +/- a +/- b +/- c and full side lengths are 2*norm of each axis. Boxes use Source units, Z up, rounded to 0.001."""
_HEAD_POSE_CLAUSE = """camera_pose and player_velocity (instantaneous body linear velocity)"""
_COORDINATES_SENTENCE = """ Visible bbox_3d centers and half_axes, camera_pose, and player_velocity use Source world coordinates: map-fixed horizontal X/Y, +Z up; gravity acts along -Z. Length unit is Source unit, time unit is second; velocity is unit/s. Positions, half_axes and velocity round to 0.001. The local list contains only currently visible detections, even with world coordinates. Head/camera coordinates are x forward, y left, z up (FLU), including pitch; camera up need not align with world up. camera_pose is compact T_c2w, not T_w2c (camera-to-world): position is the world eye position; forward, left, and up are head +X, +Y, and +Z expressed as world-space unit vectors. p_world = position + forward*x_camera + left*y_camera + up*z_camera. All three axis vectors are supplied; no rotation matrix or cross-product is needed. bbox_2d is already projected; agents need not calculate a projection matrix to select an image target."""


LAYOUT_3D_BULLET = """- layout_3d: whole-scene layout refreshed every observation; objects maps obj_global_id to {semantic_class, bbox_3d}, using the shared geometry contract and perception.proprioception camera pose for frame transforms. Objects behind you, occluded or outside the view are included: layout presence does not establish visibility. Moving boxes update; static geometry repeats. This oracle reduces exploration, cross-view spatial integration and layout memory maintenance, and supplies off-screen dynamic geometry; it adds no causal graph, complete object states or solution. Entries depend on scene annotations, physical active_when gates, identity resolution and channel filtering; absence alone does not establish a device's activation state. Before the entrance opens, perception may show only the entrance door while layout_3d already describes the chamber. Layout membership alone does not authorize entity-target actions; those require a current-visible obj_frame_id when available in the action catalog. checkpoint_volume regions appear only with plan."""

OBJECT_ID_BULLET = """- obj_global_id: opaque map-scoped identity of eight hexadecimal characters, derived from targetname, entity_index and engine class; associates entities across {identity_sources}. A changed engine index gives a new ID (including replacement cubes/turrets).{plan_reference_rule} Synthetic geometry uses null engine index. Event feedback has no instance identity. obj_global_id is for cross-frame association, not an action argument. Object-target actions use the current visible object's obj_frame_id; a historical sighting is insufficient."""

EVENT_FEEDBACK_BULLET = """- event_feedback: global allowlisted event deltas since the previous observation, not a state snapshot. Events are anonymous: device is a family, not an instance; event_name identifies the event, game_time_seconds its cumulative gameplay time, and portal_color appears where applicable. Unseen, occluded or off-screen objects can emit events regardless of other enabled channels. No obj_global_id, grounding_status, entity name/index, location or causal relation is supplied. Infer instance associations from actions and observations; unique families or timing can help. Engine output filtering and duplicate suppression apply. No historical replay on first sighting, or seen, predicate, progress or checkpoint-completion telemetry."""

PLAN_BULLET = """- solution_plan: Solution Assistance; the author's fixed grounded solution. Each {name} is a spec alias followed by (obj_global_id); look up that ID's semantic_class and bbox_3d in layout_3d. The plan is an intended route, not current progress; verify steps from observations. checkpoint_volume denotes an annotated region, not a device or progress signal. With plan enabled, all such regions are eligible for layout_3d and visible-object annotations regardless of progress. A missing visible box does not mean a milestone is satisfied."""


def _join_and(items: list[str]) -> str:
    """Oxford-join a list: one item bare, two with 'and', three plus with ', and'."""
    if len(items) <= 1:
        return "".join(items)
    if len(items) == 2:
        return " and ".join(items)
    return ", ".join(items[:-1]) + ", and " + items[-1]


def _context_fields(policy: PromptPolicy, *, memory_enabled: bool) -> str:
    """The most-stable-first field-ordering list, listing enabled groups."""
    groups = []
    if policy.solution_plan:
        groups.append("run context (solution_plan)")
    if policy.layout_3d:
        groups.append("global layout (layout_3d; refreshed each observation)")
    if memory_enabled:
        groups.append("your carried memory")
    current_state = ["action_feedback"]
    if policy.perception:
        current_state.append("perception")
    if policy.event_feedback:
        current_state.append("event_feedback")
    groups.append("current-state data (" + ", ".join(current_state) + ")")
    return ", ".join(groups)


def _last_actions_bullet(policy: PromptPolicy) -> str:
    if policy.execution_feedback:
        execution_clause = _EXECUTION_FEEDBACK_CLAUSE
        judge_tail = ", never from status or detail"
    else:
        execution_clause = ". No execution status or detail is reported while execution feedback is disabled"
        judge_tail = ""
    sources = [name for on, name in (
        (policy.event_feedback, "event_feedback"),
        (policy.perception, "perception"),
    ) if on] + ["the images"]
    return (
        "- action_feedback: the preceding execution round's response; absent on "
        "the first observation. last_actions lists all requested actions in request "
        "order. Each entry contains name and "
        "arguments (a single null-action entry if the decision was unparseable)"
        + execution_clause + ". Judge what actually happened from "
        + _join_and(sources) + judge_tail
        + ". Only this round is supplied, not earlier action history."
    )


def _perception_bullet(policy: PromptPolicy) -> str:
    if policy.geometry_3d:
        bbox_3d_field = _BBOX_3D_FIELD
        camera_pose = _HEAD_POSE_CLAUSE
    else:
        bbox_3d_field = camera_pose = ""
    identity_clause = (
        " obj_global_id supplies the stable identity described below."
        if policy.stable_object_ids else " No stable object IDs are supplied; obj_frame_id remains available for current-frame targeting.")
    return (
        "- perception: current snapshot with proprioception (camera state) and "
        "exteroception (external objects). Engine line-of-sight tests use at most "
        "eight bounding-surface samples; if any is visible, the full object box is "
        "provided, including occluded portions. bbox_2d is its clipped projection, "
        "not a visible-region mask. Exteroception fields: obj_frame_id (positive"
        " integer object label valid only in this frame), semantic_class, "
        "bbox_2d" + bbox_3d_field + ". bbox_2d is [x_min, y_min, x_max, "
        "y_max] normalized to [0,1], y increasing downward."
        + identity_clause + " Proprioception contains "
        + (camera_pose if camera_pose else "no 3D self-state") + "."
    )


def _portal_perception_bullet(*, grounded_control: bool) -> str:
    common = (
        "- Portals and perception: engine rays never pass through portals. "
        "An object visible only through one produces no current visible detection "
        "or actionable obj_frame_id. Historical sightings do not establish current visibility. "
    )
    if not grounded_control:
        return common + (
            "Use turn to adjust the view from visual evidence, then use the "
            "available basic actions, or pass through the portal for a direct view."
        )
    return common + (
        "aim_at_entity cannot target it. aim_at_image_point binds to a fixed "
        "world hit on this side, not the object visible beyond the portal; "
        "moving before aiming can change its apparent alignment. "
        "move_to_image_point targets the portal surface, not a surface visible "
        "beyond it. Traverse for a direct view when needed."
    )


def _semantic_class_bullet(policy: PromptPolicy) -> str:
    channels = [name for on, name in (
        (policy.perception, "perception"),
    ) if on]
    return ("- semantic_class: one fixed vocabulary shared by "
            + _join_and(channels) + ": " + _SEMANTIC_CLASSES
            + ". dynamic_prop and brush are generic fallbacks for engine "
              "classes without gameplay meaning.")


def build_observation_protocol(
    policy: PromptPolicy | None = None, *, memory_enabled: bool = True,
    grounded_control: bool = False,
) -> str:
    """Assemble the observation section for one run's enabled channels.

    The header, tail, and the action_feedback cadence bullet always render;
    each optional channel's bullet appears exactly when its flag is on.
    """
    policy = policy or PromptPolicy()
    policy.validate()
    from pbench.profile import profile_section

    image = profile_section("image")
    control = profile_section("control")
    width, height = policy.obs_image_size or (image["capture_width"], image["capture_height"])
    hfov = control["image_horizontal_fov_deg"]
    vfov = math.degrees(2 * math.atan(math.tan(math.radians(hfov) / 2)
                                    / control["image_aspect_ratio"]))
    calibration = (
        f"- Fixed image calibration: image_size=[{width},{height}] (width,height); "
        f"horizontal_fov_degrees={hfov:.6f}; vertical_fov_degrees={vfov:.6f}. "
        "Image origin is top-left, x right, y down; fixed for every observation."
    )
    if policy.perception:
        calibration += " Visible annotations are engine object boxes."
    if policy.layout_3d:
        calibration += " layout_3d contains engine scene boxes."
    bullets = [calibration, _last_actions_bullet(policy)]
    if policy.geometry_3d or policy.layout_3d:
        geometry = "- Shared 3D geometry: " + _BBOX_3D_SENTENCE
        if policy.geometry_3d:
            geometry += _COORDINATES_SENTENCE
        bullets.append(geometry)
    if policy.execution_feedback and policy.perception and policy.geometry_3d:
        bullets.append(
            "- action_feedback.pose_trace: shared self-pose samples for only the preceding "
            "action list: life_id, game_time_seconds, camera_pose (shared geometry contract). "
            "Samples occur approximately every game second during execution and at executed "
            "action start/end; identical time-and-pose samples are deduplicated. Associate "
            "them with actions using action_feedback.last_actions[].execution.timing. "
            "Missing reads remain gaps: no interpolation, inferred positions or intermediate "
            "images. Sampling stops at death; never connect lives. The trace ends with "
            "execution, before observation preparation.")
    if policy.perception:
        bullets.append(_perception_bullet(policy))
        if policy.layout_3d:
            bullets.append(LAYOUT_3D_BULLET)
        bullets.append(_portal_perception_bullet(grounded_control=grounded_control))
    if policy.stable_object_ids:
        sources = ["visible observations"]
        if policy.layout_3d:
            sources.append("layout_3d")
        if policy.solution_plan:
            sources.append("solution_plan")
        bullets.append(OBJECT_ID_BULLET.format(
            identity_sources=_join_and(sources),
            plan_reference_rule=" Fixed plan references do not rebind." if policy.solution_plan else ""))
    if policy.perception:
        bullets.append(_semantic_class_bullet(policy))
    if policy.event_feedback:
        bullets.append(EVENT_FEEDBACK_BULLET)
    if policy.solution_plan:
        bullets.append(PLAN_BULLET)
    image_order = (
        "Memory-referenced frames come first, at half the current frame width and height "
        "(426x240 for an 852x480 current frame); the current-state frame comes last "
        "at the configured observation resolution. Historical images may lose small details; "
        "use the current frame for precise visual grounding."
        if memory_enabled else "The attachment is the current-state frame.")
    header = (OBSERVATION_HEADER
              .replace("{context_fields}", _context_fields(policy, memory_enabled=memory_enabled))
              .replace("{image_order}", image_order))
    if policy.event_feedback:
        bullets.append(
            "- Portal events: OnDisappeared with portal_color reports that the "
            "portal was confirmed absent at the event's time, for example after "
            "surface motion or fizzler clearing. OnFizzleAllPortals reports a "
            "fizzler clearing both colors. These are historical transitions; "
            "a later placement can restore a portal. Use the latest observation "
            "to determine its current state.")
    return "\n\n".join([header, *bullets, OBSERVATION_TAIL])

DECISION_PROTOCOL = """## Decisions

Include `observation` (task-relevant facts){annotation_rule}, and 1-{max_actions} items in `actions`, always an array even for one action. Each item has catalog-matching `name` and `arguments`.{memory_rule}{notes_rule}
Example; adapt facts, targets and actions to current evidence:
{decision_example}
No extra fields; numbers must be finite. Do not invent object identities or coordinates.{grounded_intro}

### Execution rounds

- Actions execute in list order without intervention between them. A rejected or failed action stops the round; remaining actions are skipped{skipped_feedback}.
- Timed input is capped at {max_round_seconds} seconds per round, summed across move_for_duration, wait{timed_composites}. Reaching the cap stops execution; any remaining actions are skipped. The split across actions is unrestricted.
- Combine actions determined from current evidence that need no intermediate feedback; using the full cap is optional. Stop the list before a step whose choice or target requires a new observation.
{target_resolution}- Body-relative inputs such as move_for_duration and turn use the orientation at their execution time.

### Action execution semantics

- move_for_duration holds its requested direction for the specified duration, then releases it. Movement keys do not stay held across actions. Releasing a key does not immediately remove velocity; pausing between actions and for observation preserves the current motion state. For a running jump, build horizontal speed immediately before jump.
- jump sends one brief jump-key hold, then releases it; it does not wait for the apex or landing and does not automatically hold a movement direction. Use wait or another action to advance the remaining flight. wait advances the running game without adding movement input; gravity, momentum and mechanisms continue to act.
- crouch keeps Ctrl held across actions, rounds, and pauses until uncrouch; death releases it. This persistent posture is separate from the movement keys released after each action.
- Each action follows its catalog-defined inputs and termination conditions. Interpret execution status using the Observations contract and verify effects from subsequent observations.

## Targeting and movement

### Targets

{image_target_rule}
{navigation_target}
{label_targets}
{frame_freeze}
- {frame_rules}
{coord_note}

### Controller limits

- Timed actions use wall-clock seconds at normal game speed, capped by remaining budget; controller timeouts are also bounded by it. In-place E actions do not move or aim.
- Distance divided by steady speed is only a rough movement-duration estimate. Starting, braking and turning change travel time; navigation controllers do not model gel dynamics."""

GROUNDED_CONTROL_PROTOCOL = """## Grounded controller behavior

Action catalog defines each skill's parameters, preconditions and behavior; these shared rules apply to composites using current engine geometry:

- ID-indexed composites bind to the decision-frame entity. Moving targets can be missed.
- Intermediate approach and crossing stages may return with nonzero velocity; releasing movement keys does not imply rest. Ordinary move_to_image_point waits for horizontal motion to settle inside its arrival region. Other skills follow their catalog-defined completion conditions.
- Interaction composites send one E tap.
- Ordinary image-point navigation, pickup, pedestal pressing, floor-button approach and stair climbing level pitch before moving and after successful completion. Pickup, pedestal pressing and floor-button approach settle before interaction or completion. Failed actions may leave the view tilted."""

RUN_LIFECYCLE = """### Run lifecycle

- Death ends the current life, not the run. The chamber is restored to its start-of-life state: objects, devices, doors, portals, and your effects reset. You respawn at the elevator exit, before pre_entrance_door; pass it and then entrance_door again.
- Lives are unbounded. Time spent in earlier lives is not refunded. The run ends on chamber completion or an exhausted run limit.
- life_id increases with each new life; env_step is never reset by a death.
- Timed mechanisms advance while the game runs. A reasoning pause does not reset their remaining duration."""

_RUN_LIFECYCLE_MEMORY_BULLET = """
- Your memory notebook survives death, including referenced frames. Keep learned connections and failed attempts, but treat pre-death device states and object positions as stale."""


RUN_BUDGET = """### Run budget

- Play-time budget: {budget_seconds} seconds of game time for the entire run, shared across lives.
- Model-call budget: at most {max_model_calls} complete model returns. Empty content, invalid JSON and invalid actions still count; failed transport attempts and incomplete streams do not consume this budget.
- Action cap: at most {max_actions} actions per decision.
- Clock rule: {clock_rule}"""

_CLOCK_RULE_PAUSED = (
    "game time advances only while your submitted actions are being "
    "executed -- the world is paused while you reason, so thinking longer "
    "or writing more costs no play time."
)
_CLOCK_RULE_CHARGED = (
    "model thinking time is charged to the play-time budget as well, "
    "together with the time your actions take to execute."
)


def build_run_budget(
    *,
    budget_seconds: float,
    max_model_calls: int,
    max_actions: int,
    count_agent_time: bool = False,
) -> str:
    """Quantify the run's three budgets and the clock rule.

    The numbers come from the run's own configuration, so the agent plans
    against the limits that will actually be enforced. The clock rule
    sentence follows ``run.count_agent_time``: false pauses the world during
    inference (thinking is free), true charges inference to the budget.
    """
    clock_rule = _CLOCK_RULE_CHARGED if count_agent_time else _CLOCK_RULE_PAUSED
    budget_seconds_out = f"{float(budget_seconds):g}"
    return (
        RUN_BUDGET.replace("{budget_seconds}", budget_seconds_out)
        .replace("{max_model_calls}", str(int(max_model_calls)))
        .replace("{max_actions}", str(int(max_actions)))
        .replace("{clock_rule}", clock_rule)
    )


def build_run_lifecycle(*, memory_enabled: bool = True) -> str:
    """The lifecycle section; the notebook bullet rides the memory channel."""
    if memory_enabled:
        return RUN_LIFECYCLE + _RUN_LIFECYCLE_MEMORY_BULLET
    return RUN_LIFECYCLE


def build_memory_protocol(max_chars: int, max_images: int, *, camera_pose_enabled: bool = False) -> str:
    """Describe the amnesia contract and the notebook the model must keep."""
    pose_rule = (
        " The harness automatically attaches capture-time camera_pose to historical entries "
        "in input images, using the same world eye position and forward/left/up axes as "
        "current perception. This is the historical pose, not your current pose. "
        "Do not output camera_pose in memory updates; accidentally copied poses are ignored."
        if camera_pose_enabled else "")
    return f"""## Memory protocol

You have no memory between decisions beyond the supplied notebook and referenced frames. Input `memory` is your previous notebook, absent on the first decision. Read it with current evidence and return the notebook for the next decision:
{{"memory": {{"text": "...", "images": [{{"life_id": 0, "env_step": 3, "note": "..."}}]}}}}
- text: retain useful facts, hypotheses, object identities, failed attempts, and next steps. Limit: {max_chars} characters; excess is truncated.
- images: select from the supplied memory frames and current RGB frame by (life_id, env_step), with an optional note. Removed frames cannot be recalled later, even if you remember their IDs. At most {max_images} frames are reattached next decision; the list replaces the previous selection. Order frames by retention priority: only the first {max_images} valid, unique entries survive overflow. Unavailable references are dropped; if a nonempty selection has no valid entries, previous images are retained. An explicit empty list clears images; omitting images keeps them.
- note: your optional model-authored caption explaining why the frame matters, at most 160 characters. For an already retained frame, omitting note preserves its previous note; an empty string or null clears it.{pose_rule}
- Preserve complementary views and key states rather than near-duplicate frames; record important small details in text or image notes before they are reduced in historical attachments.
- Input memory_update_feedback, when present, reports rejection or repairs of your previous update. Read the supplied notebook as the authoritative committed result and correct the reported issues.
- Omitting `memory` or returning null preserves the previous notebook. Replace stale content rather than appending indefinitely."""


def _parameter_text(schema):
    """Render parameter constraints recursively, including timed input segments."""
    kind = schema["type"]
    if "enum" in schema:
        text = "|".join(json.dumps(value) for value in schema["enum"])
    elif kind == "array":
        text = f"array<{_parameter_text(schema['items'])}>"
    elif kind == "object":
        required = schema.get("required", [])
        text = "{" + "; ".join(
            f"{name}{'' if name in required else '?'}: {_parameter_text(value)}"
            for name, value in schema["properties"].items()
        ) + "}"
    else:
        text = kind
    constraints = []
    for key, label in (("minimum", ">="), ("maximum", "<="),
                       ("exclusiveMinimum", ">"), ("exclusiveMaximum", "<"),
                       ("minItems", "length>="), ("maxItems", "length<=")):
        if key in schema:
            constraints.append(f"{label}{schema[key]}")
    if schema.get("uniqueItems"):
        constraints.append("unique items")
    if "default" in schema:
        constraints.append("default=" + json.dumps(schema["default"]))
    if constraints:
        text += " (" + ", ".join(constraints) + ")"
    if schema.get("description"):
        text += " [" + schema["description"] + "]"
    return text


def build_action_prompt(max_actions: int = MAX_ACTIONS_PER_DECISION,
                        *, include_grounded: bool = False) -> str:
    """Derive a readable catalog from the same schema used for validation."""
    schema = decision_schema(max_actions=max_actions,
                             include_grounded=include_grounded)
    egocentric_names = {spec.name for spec in EGOCENTRIC_ACTION_SPECS}
    lines = [
        "## Action catalog",
        "Signatures document JSON arguments, not function calls. ? marks optional arguments; defaults are shown. Omitted controller settings use defaults; use {} for no arguments.",
        "Egocentric basic actions control body-relative movement, posture and view. Actions enforce their held-object preconditions; this is not raw keyboard/mouse control.",
    ]
    if include_grounded:
        lines.append("[grounded] marks a scene-target or object-interaction skill for approach, alignment, interaction or traversal; targeting rules apply.")
    for action in schema["properties"]["actions"]["items"]["oneOf"]:
        name = action["properties"]["name"]["const"]
        parameters = action["properties"]["arguments"]
        # Keep optional intent arguments; omit only controller tuning knobs.
        documented_properties = {}
        for key, value in parameters["properties"].items():
            if key not in parameters["required"] and key in {"timeout_s", "tolerance", "search_radius"}:
                continue
            # Types, bounds and enums remain schema-derived. These descriptions
            # repeat the targeting/time contracts or the signature itself.
            if key in {"obj_frame_id", "image_xy", "direction", "degrees", "portal_color", "seconds"}:
                value = {name: item for name, item in value.items() if name != "description"}
            documented_properties[key] = value
        documented_parameters = {**parameters, "properties": documented_properties}
        arguments = _parameter_text(documented_parameters)
        marker = "[grounded] " if name not in egocentric_names else ""
        lines.append(f"- {name} {arguments}: {marker}{action['description']}")
    return "\n".join(lines)


PORTALBENCH_PROTOCOL_HEADER = """# Interaction protocol"""


ACTION_EXAMPLES = """## Action examples

Example action lists; use them inside the decision JSON and adapt targets and durations to current evidence.
- Aim at the screen center, then fire the blue portal there:
  [{"name":"aim_at_image_point","arguments":{"image_xy":[0.5,0.5]}},{"name":"fire_portal","arguments":{"portal_color":"blue"}}]
- Running jump over a gap: build forward speed, jump, then let the arc play out (the pause between actions preserves the speed):
  [{"name":"move_for_duration","arguments":{"keys":["w"],"seconds":1.0}},{"name":"jump","arguments":{}},{"name":"wait","arguments":{"seconds":1.0}}]
- Brake after forward movement with a brief opposite input; adapt durations to your current speed:
  [{"name":"move_for_duration","arguments":{"keys":["w"],"seconds":1.0}},{"name":"move_for_duration","arguments":{"keys":["s"],"seconds":0.1}}]
- Walk a diagonal: one combo item or two single keys spell the same move_for_duration:
  [{"name":"move_for_duration","arguments":{"keys":["wd"],"seconds":1.0}}]
"""


def build_action_examples(max_actions: int, *, grounded_control: bool = False) -> str:
    """Keep only example lists that fit this run's actual action cap."""
    header, *examples = ACTION_EXAMPLES.split("\n- ")
    selected = []
    for example in examples:
        action_list = next(line.strip() for line in example.splitlines()
                           if line.strip().startswith("[{"))
        actions = json.loads(action_list)
        if not grounded_control and any(a["name"] == "aim_at_image_point" for a in actions):
            continue
        if len(actions) <= max_actions:
            selected.append(example)
    return "\n- ".join([header, *selected])


def _goal_section(goal: str) -> str:
    return f"""# Task

{GAME_INTRODUCTION}
{goal or DEFAULT_GOAL}
Completion requires passing through the exit_door; opening it or crossing another door is insufficient. The environment determines completion and stops the run."""


def decision_protocol_text(
    max_actions: int = MAX_ACTIONS_PER_DECISION,
    *,
    grounded_control: bool = False,
    policy: PromptPolicy | None = None,
    memory_enabled: bool = True,
    anti_distillation: bool = False,
) -> str:
    """Render output, execution, and targeting rules for enabled capabilities."""
    policy = policy or PromptPolicy()
    policy.validate()
    if grounded_control:
        frame_rules = (
            "There are no actions accepting world-coordinate arguments. "
            "Grounded targets use image points, entity labels, or portal colors.\n- No raw mouse input is available; "
            "control the view through catalog actions.")
        frame_freeze = (
            "- Frozen targets: All image_xy targets in one action list are resolved together"
            " from the current decision image before any action executes."
            " For example, move_to_image_point followed by aim_at_image_point"
            " aims at the world hit selected in the original decision image,"
            " not a pixel in the view after moving. To select a target from"
            " the new view, end the list and request a fresh observation.")
    else:
        frame_rules = (
            "There are no world-coordinate actions and no raw mouse input; "
            "aim using body-relative turn actions.")
        frame_freeze = ""
    if policy.perception and grounded_control:
        label_targets = (
            "- Entity targets: aim_at_entity and ID-indexed composites use obj_frame_id, a positive"
            " integer identifying an object in this decision frame, and bind"
            " to that entity before execution. IDs may change or be reused"
            " next frame; never use an ID from an earlier frame or another source.")
    elif grounded_control:
        label_targets = (
            "- Entity targets: This run supplies no visible obj_frame_id. ID-indexed "
            "actions such as aim_at_entity cannot be used; use image-point or "
            "body-relative actions instead.")
    else:
        label_targets = ""
    coord_note = ""
    if policy.geometry_3d or policy.layout_3d or grounded_control:
        coord_note = (
            "- Remembered coordinates may be stale: moving objects and resets "
            "can invalidate saved positions.")
        if policy.geometry_3d or policy.layout_3d:
            coord_note += (
                " A bounding-box center locates an object; it does not "
                "guarantee a walkable destination or a portal-compatible surface.")
    if max_actions >= 2 and grounded_control:
        example = {
            "observation": "A portal-compatible surface is centered in view; my hands are empty.",
            "reasoning": "Aim at that surface and fire without intermediate feedback.",
            "actions": [
                {"name": "aim_at_image_point", "arguments": {"image_xy": [0.5, 0.5]}},
                {"name": "fire_portal", "arguments": {"portal_color": "blue"}},
            ],
        }
    else:
        example = {
            "observation": "There is clear ground ahead.",
            "reasoning": "Take a short forward step, then inspect the new position.",
            "actions": [{"name": "move_for_duration", "arguments": {"keys": ["w"], "seconds": 0.3}}],
        }
    if anti_distillation:
        example.pop("reasoning")
        example = {"observation": example["observation"], "notes": None,
                   "actions": example["actions"]}
    if memory_enabled:
        example["memory"] = {"text": "Inspect the result of the previous inputs.", "images": []}
    replacements = {
        "annotation_rule": ("" if anti_distillation else
                            ", `reasoning` (why the sequence follows and where feedback is needed)"),
        "notes_rule": (
            " `notes` is an optional field for brief remarks, if you find them useful."
            " Keep it under 300 characters. It is logged only: it is not executed,"
            " saved to memory, or included in subsequent model inputs."
            " Return an empty string or null when unused."
            if anti_distillation else ""),
        "max_actions": str(max_actions),
        "max_round_seconds": f"{MAX_ROUND_SECONDS:g}",
        "decision_example": json.dumps(example, separators=(",", ":")),
        "memory_rule": (" Also return `memory` as described in Memory protocol."
                        if memory_enabled else ""),
        "grounded_intro": (" Grounded control skills are also available."
                           if grounded_control else ""),
        "skipped_feedback": (" (reported in action_feedback.last_actions with status skipped)"
                             if policy.execution_feedback else ""),
        "timed_composites": "",
        "target_resolution": (
            "- All image and label targets resolve against this decision's frame before execution. "
            "Earlier actions cannot retarget later ones.\n" if grounded_control else ""),
        "image_target_rule": (
            "- Image points are normalized [x,y] in [0,1], with [0,0] at the top-left of the current image."
            if grounded_control else ""),
        "navigation_target": (
            "- Surface targets: aim_at_image_point ray-casts a scene surface "
            "in the decision frame and tracks the frozen world hit; a missing hit fails. "
            "fire_portal_at uses the same surface targeting, then fires. "
            "move_to_image_point traces the ray to a movement-blocking surface."
            if grounded_control else
            "- Only view direction is targeted; no navigation or entity-center alignment is available."),
        "label_targets": label_targets,
        "frame_freeze": frame_freeze,
        "frame_rules": frame_rules,
        "coord_note": coord_note,
    }
    text = DECISION_PROTOCOL
    for key, value in replacements.items():
        text = text.replace("{" + key + "}", value)
    return text


def build_agent_system_prompt(
    *,
    goal: str = DEFAULT_GOAL,
    memory_budget=None,
    max_actions: int = MAX_ACTIONS_PER_DECISION,
    grounded_control: bool = False,
    policy: PromptPolicy | None = None,
    budget_seconds: float | None = None,
    max_model_calls: int | None = None,
    max_interactions: int | None = None,
    count_agent_time: bool = False,
    decision_procedure: str | None = None,
    anti_distillation: bool = False,
) -> str:
    """Assemble the game, protocol, and catalog modules for one run.

    Task and completion lead, followed by the interaction protocol and
    action catalog. Game mechanics and calibrated motion references follow
    as reference material, before examples and the final response contract.
    ``policy`` (a PromptPolicy converted from the run's observation
    flags) decides which observation and decision sub-sections appear, and
    ``memory_budget`` (a MemoryBudget) enables the memory protocol
    subsection (passing None omits it for runs with the notebook channel
    disabled). ``max_actions`` is the run's per-decision action-list cap and
    is stated in the decision rules and run budget.
    ``grounded_control`` swaps in the grounded-control arm's frame rules,
    admits the composite catalog, and includes grounded controller behavior before the examples.
    ``budget_seconds``/``max_model_calls`` (from the run's own budgets)
    render the Run budget section with the run's real numbers and the clock
    rule for ``count_agent_time``; passing None omits the section (used by
    tests and any caller without run budgets at hand).
    """
    policy = policy or PromptPolicy()
    memory_enabled = memory_budget is not None and memory_budget.enabled
    modules = [
        _goal_section(goal),
        PORTALBENCH_PROTOCOL_HEADER,
        "## Run rules",
    ]
    if budget_seconds is not None and max_model_calls is not None:
        budget = build_run_budget(
            budget_seconds=budget_seconds,
            max_model_calls=max_model_calls,
            max_actions=max_actions,
            count_agent_time=count_agent_time,
        )
    elif max_interactions is not None:
        budget = "### Run budget\n\n"
        if budget_seconds is not None:
            budget += f"- Play-time budget: {budget_seconds:g} seconds of game time for the entire run.\n"
        clock_rule = _CLOCK_RULE_CHARGED if count_agent_time else _CLOCK_RULE_PAUSED
        budget += f"- Action cap: at most {max_actions} actions per decision.\n- Clock rule: {clock_rule}"
    else:
        budget = ""
    if max_interactions is not None:
        budget += (
            f"\n- Interaction budget: at most {max_interactions} action-list submissions, including rejected submissions."
            " Internal model calls and tool use do not consume interactions."
        )
    if budget:
        modules.append(budget)
    modules.append(build_run_lifecycle(memory_enabled=memory_enabled))
    modules.append(build_observation_protocol(
        policy, memory_enabled=memory_enabled, grounded_control=grounded_control))
    modules.append(decision_protocol_text(
        max_actions, grounded_control=grounded_control,
        policy=policy, memory_enabled=memory_enabled,
        anti_distillation=anti_distillation))
    if memory_enabled:
        modules.append(build_memory_protocol(
            memory_budget.max_chars, memory_budget.max_images,
            camera_pose_enabled=policy.perception and policy.geometry_3d))
    modules.append(build_action_prompt(max_actions=max_actions,
                                       include_grounded=grounded_control))
    if grounded_control:
        modules.append(GROUNDED_CONTROL_PROTOCOL)
    modules.extend((GAME_ELEMENTS, GAME_MOTION_REFERENCE))
    modules.append("# Examples")
    modules.append(build_action_examples(max_actions, grounded_control=grounded_control))
    if decision_procedure:
        modules.append(decision_procedure)
    modules.append(RESPONSE_FORMAT_CONTRACT)
    return "\n\n".join(modules)
