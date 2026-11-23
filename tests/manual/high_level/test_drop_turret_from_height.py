"""Drop the turret currently held by the player from height."""

from _live_game import live_controller, parser, print_result


def main() -> None:
    cli = parser("Drop the currently held turret from height")
    args = cli.parse_args()
    with live_controller(args) as controller:
        print_result(controller.drop_turret_from_height())


if __name__ == "__main__":
    main()
