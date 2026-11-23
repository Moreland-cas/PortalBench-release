"""Traverse the currently active portal of one requested color."""

from _live_game import live_controller, parser, print_result


def main() -> None:
    cli = parser("Go through the blue or orange portal")
    cli.add_argument("color", choices=("blue", "orange"))
    args = cli.parse_args()
    with live_controller(args) as controller:
        print_result(controller.traverse_portal(args.color, debug=True))


if __name__ == "__main__":
    main()
