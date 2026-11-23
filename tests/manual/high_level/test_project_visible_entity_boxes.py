"""Project visible entity boxes and save an overlay of the current game view."""

from pathlib import Path

from _live_game import live_controller, parser


DEFAULT_OUTPUT = Path("portal2_visible_entity_boxes.png")


def main() -> None:
    cli = parser("Draw projected boxes for currently visible entities")
    cli.add_argument("--width", type=int, default=1280)
    cli.add_argument("--height", type=int, default=720)
    cli.add_argument("--classname", action="append", dest="classnames")
    cli.add_argument("--visibility-mode", choices=("all_corners", "nearest_corner"), default="all_corners")
    cli.add_argument("--batch-size", type=int, default=2)
    cli.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = cli.parse_args()

    import cv2
    from pbench.control import InstanceProjectionResult

    image_size = (args.width, args.height)
    classnames = tuple(args.classnames) if args.classnames else None
    with live_controller(args) as controller:
        refs = controller.find_visible_instance_entities(
            image_size,
            classnames=classnames,
            visibility_mode=args.visibility_mode,
        )
        projections = controller.project_instance_bboxes(
            image_size, refs, batch_size=args.batch_size
        )
        background = controller.window_controller.capture_window_bgr(image_size)
        overlay = controller.draw_instance_bboxes(
            InstanceProjectionResult(
                instances=tuple(projections),
                instance_id_to_targetname={
                    item.entity_index: item.targetname for item in projections
                },
            ),
            image_size,
            background_bgr=background,
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        if not cv2.imwrite(str(args.output), overlay):
            raise RuntimeError(f"failed to save {args.output}")
        print(
            "visible refs: "
            f"{[(ref.entity_index, ref.classname, ref.targetname) for ref in refs]}"
        )
        print(f"saved overlay: {args.output.resolve()}")
        if args.output.resolve() == DEFAULT_OUTPUT.resolve():
            print("::WEB_ARTIFACT::visible_entity_boxes", flush=True)


if __name__ == "__main__":
    main()
