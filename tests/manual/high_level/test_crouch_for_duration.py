"""Hold crouch for a fixed duration, then release it."""

import time

from _live_game import live_controller, parser, print_result


def main() -> None:
    cli = parser("Hold crouch for a fixed duration")
    cli.add_argument("--duration", type=float, default=2.0)
    args = cli.parse_args()
    with live_controller(args) as controller:
        print_result(controller.crouch())
        time.sleep(args.duration)
        print_result(controller.uncrouch())


if __name__ == "__main__":
    main()
