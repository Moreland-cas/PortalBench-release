"""Aim at one normalized point in the current game image."""

from _live_game import live_controller, parser, print_pose_delta, print_result


def main() -> None:
    cli = parser("Aim at normalized image coordinates U V")
    cli.add_argument("u", type=float)
    cli.add_argument("v", type=float)
    args = cli.parse_args()
    with live_controller(args) as controller:
        before = controller.read_pose()
        result = controller.aim_at_image_point((args.u, args.v))
        after = controller.read_pose()
        print_result(result)
        print_pose_delta(before, after)


if __name__ == "__main__":
    main()
