"""Turn the current player view by a requested number of degrees."""

from _live_game import live_controller, parser, print_pose_delta, print_result


def main() -> None:
    cli = parser("Turn the player view left, right, up, or down")
    cli.add_argument("direction", choices=("left", "right", "up", "down"))
    cli.add_argument("degrees", type=float)
    args = cli.parse_args()
    with live_controller(args) as controller:
        before = controller.read_pose()
        print_result(controller.turn(args.direction, args.degrees))
        after = controller.read_pose()
        print_pose_delta(before, after)


if __name__ == "__main__":
    main()
