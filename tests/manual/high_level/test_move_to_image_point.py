"""Navigate toward one normalized point in the current game image."""

from _live_game import live_controller, parser, print_result


def main() -> None:
    cli = parser("Navigate to normalized image coordinates U V")
    cli.add_argument("u", type=float)
    cli.add_argument("v", type=float)
    cli.add_argument("--tolerance", type=float, default=48.0)
    cli.add_argument("--timeout", type=float, default=None)
    args = cli.parse_args()
    with live_controller(args) as controller:
        print_result(controller.move_to_image_point(
            (args.u, args.v), tolerance=args.tolerance, timeout_s=args.timeout
        ))


if __name__ == "__main__":
    main()
