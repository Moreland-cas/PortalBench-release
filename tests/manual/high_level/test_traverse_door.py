"""Run one door trial from the current pose or an explicit door-local pose.

Example (start 40 units in front and 30 sideways, facing into the doorway):
python tests/manual/high_level/test_traverse_door.py --targetname @exit_door \
    --start-local 40 30 0.1 --yaw-offset 0 --open-door

This script never reloads maps or clears player_passed. Reload the map between
trials that complete a level. Arbitrary teleports can overlap solid geometry.
"""

from dataclasses import asdict
import json
import math
from pathlib import Path
import time

from _live_game import live_controller, parser, print_result
from pbench.control import EntityRef
from pbench.control.common.geometry import shortest_angle_delta


def main():
    cli = parser("Measure a traverse_door trial, including near pose alignment")
    cli.add_argument("--targetname", default="@exit_door")
    cli.add_argument("--entity-index", type=int)
    cli.add_argument("--start-local", type=float, nargs=3, metavar=("X", "Y", "Z"))
    cli.add_argument("--yaw-offset", type=float, help="degrees relative to door-local -X")
    cli.add_argument("--pitch", type=float, default=0)
    cli.add_argument("--open-door", action="store_true", help="open this door before the trial")
    cli.add_argument("--timeout", type=float, default=12)
    cli.add_argument("--report", type=Path, default=Path("data/tmp/door_alignment_trial.json"))
    args = cli.parse_args()
    if args.start_local and not all(math.isfinite(v) for v in args.start_local):
        cli.error("start-local coordinates must be finite")
    with live_controller(args) as controller:
        core = controller.controller
        door = EntityRef(args.targetname, args.entity_index)
        data = core.get_door_navigation(door)
        corners = data["corners"]
        axes = [tuple(corners[j][i] - corners[0][i] for i in range(3)) for j in (4, 2, 1)]
        extents = [math.sqrt(sum(v * v for v in axis)) for axis in axes]
        axes = [tuple(v / length for v in axis) for axis, length in zip(axes, extents)]
        center = tuple((corners[0][i] + corners[7][i]) / 2 for i in range(3))
        origin = tuple(center[i] - axes[2][i] * extents[2] / 2 for i in range(3))
        if args.open_door:
            core.console.command(
                f'script EntFireByHandle(EntIndexToHScript({data["entity_index"]}),'
                '"Open","",0,null,null)')
            time.sleep(0.8)
        if args.start_local:
            point = [origin[i] + sum(args.start_local[j] * axes[j][i] for j in range(3))
                     for i in range(3)]
            core.console.command('script PBench.Player.Get().SetOrigin(Vector('
                                 + ','.join(map(str, point)) + '))')
            core.console.command('script PBench.Player.Get().SetVelocity(Vector(0,0,0))')
        if args.yaw_offset is not None:
            yaw = math.degrees(math.atan2(-axes[0][1], -axes[0][0])) + args.yaw_offset
            core.console.command(f"setang {args.pitch} {yaw} 0")
        samples = []
        mouse_events = []
        read = core.read_pose
        move_mouse = core.input_controller.move_mouse
        started = time.monotonic()

        def traced_pose(*a, **kwargs):
            pose = read(*a, **kwargs)
            samples.append(dict(t=time.monotonic() - started, origin=pose.origin,
                                yaw=pose.eye_angles[1], pitch=pose.eye_angles[0]))
            return pose

        def traced_mouse(du, dv):
            mouse_events.append(dict(t=time.monotonic() - started, du=du, dv=dv))
            return move_mouse(du, dv)

        core.read_pose = traced_pose
        core.input_controller.move_mouse = traced_mouse
        try:
            result = controller.traverse_door(door_info=door, timeout_s=args.timeout)
        finally:
            core.read_pose = read
            core.input_controller.move_mouse = move_mouse
            core.release_all_inputs()
        final = read()
        report = dict(result=asdict(result), elapsed=time.monotonic() - started,
                      door=data, samples=samples, mouse_events=mouse_events,
                      final_origin=final.origin,
                      max_sample_yaw_change=max([abs(shortest_angle_delta(b["yaw"], a["yaw"]))
                                                for a, b in zip(samples, samples[1:])] + [0]))
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"trial report: {args.report.resolve()}")
        print_result(result)


if __name__ == "__main__":
    main()
