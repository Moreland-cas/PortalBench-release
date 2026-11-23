"""Place the currently held cube on one identified floor button."""

from _live_game import add_entity_arguments, entity_identity, live_controller, parser, print_result


def main() -> None:
    cli = parser("Place the held cube on a button")
    add_entity_arguments(cli, "floor button")
    args = cli.parse_args()
    with live_controller(args) as controller:
        print_result(controller.place_cube_on_button(entity_identity(args), debug=True))


if __name__ == "__main__":
    main()
