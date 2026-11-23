"""Level the player view pitch while preserving the current yaw."""

from _live_game import live_controller, parser, print_pose_delta, print_result


def main() -> None:
    args = parser("Level the player view pitch").parse_args()
    with live_controller(args) as controller:
        before = controller.read_pose()
        print_result(controller.level_view())
        after = controller.read_pose()
        print_pose_delta(before, after)


if __name__ == "__main__":
    main()
