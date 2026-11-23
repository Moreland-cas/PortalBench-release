"""Read and print the current player pose without changing game state."""

from _live_game import live_controller, parser, print_result


def main() -> None:
    args = parser("Read the current player pose").parse_args()
    with live_controller(args) as controller:
        print_result(controller.read_pose())


if __name__ == "__main__":
    main()
