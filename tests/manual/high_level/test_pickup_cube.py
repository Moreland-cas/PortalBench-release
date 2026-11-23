"""Pick up one caller-identified cube from the current game state."""

from _live_game import add_entity_arguments, entity_identity, live_controller, parser, print_result


def main() -> None:
    cli = parser("Pick up a cube by target name or entity index")
    add_entity_arguments(cli, "cube")
    args = cli.parse_args()
    with live_controller(args) as controller:
        print_result(controller.pickup_cube(entity_identity(args), debug=True))


if __name__ == "__main__":
    main()
