"""Print the current visible-object segmentation JSON."""

import json

from _live_game import live_controller, parser


def main() -> None:
    cli = parser("Print visible objects with frame-local indices and 3-D bboxes")
    cli.add_argument("--width", type=int, default=1280)
    cli.add_argument("--height", type=int, default=720)
    cli.add_argument("--max-distance", type=float, default=4096.0)
    cli.add_argument("--classname", action="append", dest="classnames")
    cli.add_argument(
        "--visibility-mode",
        choices=("all_corners", "nearest_corner"),
        default="all_corners",
    )
    cli.add_argument("--batch-size", type=int, default=2)
    cli.add_argument("--source", choices=("generic", "scene"), default="generic")
    args = cli.parse_args()

    with live_controller(args) as controller:
        segment = (
            controller.get_scene_perception
            if args.source == "scene" else controller.get_perception
        )
        result = segment(
            (args.width, args.height),
            max_distance=args.max_distance,
            classnames=(tuple(args.classnames) if args.classnames else None),
            visibility_mode=args.visibility_mode,
            batch_size=args.batch_size,
        )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
