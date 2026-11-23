"""Collect detector evidence for a manually prepared portal scene.

No firing, movement, map load or entity clearing is performed. The shared live
connection helper resumes the game and pauses it when the test finishes.
"""

from datetime import datetime
import json
from pathlib import Path
import re
import time

from _live_game import REPO_ROOT, live_controller, parser


def main():
    cli = parser("Compare portal entity remnants, detector answers and screenshot")
    cli.add_argument("--label", required=True,
                     help="empty, blue_only, linked, panel_removed, recovered, before_fizzler, or fizzled")
    cli.add_argument("--samples", type=int, default=5)
    cli.add_argument("--output", type=Path)
    args = cli.parse_args()
    if args.samples < 1 or args.samples > 30:
        cli.error("--samples must be between 1 and 30")
    output = args.output or (REPO_ROOT / "artifacts" / "portal-snapshot-live"
                            / f"{datetime.now():%Y%m%d-%H%M%S}-{args.label}")
    output.mkdir(parents=True, exist_ok=True)
    from pbench.control.grounded_control.portal_snapshot import PortalSnapshotClient
    import cv2

    report = {"label": args.label, "samples": []}
    with live_controller(args) as controller:
        report["map_name"] = controller.console.command('script printl(GetMapName())')
        # Reload only the snapshot sampler so this tool works after syncing its
        # implementation into an already bootstrapped game. Do not reset portals.
        controller.console.command('script IncludeScript("pbench/device/portal_snapshot")')
        # Source's console splits unquoted semicolons before VScript sees them.
        # Keep each command a single expression, including zero-origin handles.
        report["raw_entities"] = []
        report["entity_dumps"] = {}
        entity = 'Entities.FindByClassname(null,"prop_portal")'
        while True:
            found = controller.console.command(f'script printl({entity})')
            if "prop_portal" not in found:
                break
            description = controller.console.command(
                f'script printl("candidate index="+{entity}.entindex()'
                f'+" valid="+{entity}.IsValid()+" model="+{entity}.GetModelName()'
                f'+" origin="+{entity}.GetOrigin())')
            report["raw_entities"].append(description)
            index = re.search(r"index=(\d+)", description)
            if index:
                report["entity_dumps"][index.group(1)] = controller.console.command(
                    f'ent_dump {index.group(1)}')
            entity = f'Entities.FindByClassname({entity},"prop_portal")'
        client = PortalSnapshotClient(controller)
        for _ in range(args.samples):
            start = time.monotonic()
            record = {}
            try:
                record["snapshot"] = client.refresh()
            except Exception as exc:
                record["error"] = repr(exc)
            record["batch_wall_ms"] = (time.monotonic() - start) * 1000
            record["origin_probes"] = []
            for portal in controller.scan_portals():
                record["origin_probes"].append({
                    **portal,
                    "touch": controller.probe_portal_touch_at(portal["origin"]),
                    "linked": controller.probe_portal_traversable_at(portal["origin"]),
                })
            report["samples"].append(record)
        controller.console.command("setpause")
        image = controller.window_controller.capture_window_bgr((1280, 720))
        if not cv2.imwrite(str(output / "scene.png"), image):
            raise RuntimeError("could not save diagnostic screenshot")
        report["remaining_detectors"] = controller.console.command(
            'script printl(Entities.FindByClassname(null,"func_portal_detector"))')
    (output / "report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False), flush=True)
    print(f"diagnostic artifacts: {output.resolve()}")


if __name__ == "__main__":
    main()
