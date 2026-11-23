"""Hold crouch while moving into a world-point tolerance region."""

from _live_game import live_controller, parser, point3, print_result
from pbench.control.common.conditions import NearPoint


def main() -> None:
    cli = parser("Crouch and move into a tolerance region around world-space X Y Z")
    cli.add_argument("point", nargs=3)
    cli.add_argument("--tolerance", type=float, default=48.0)
    cli.add_argument("--timeout", type=float, default=None)
    args = cli.parse_args()
    with live_controller(args) as controller:
        print_result(controller.crouch())
        try:
            print_result(controller.move_to(
                point3(args.point),
                terminal_condition=NearPoint(
                    point3(args.point), args.tolerance,
                    xy_only=controller.config.walk_xy_only),
                timeout_s=args.timeout,
            ))
        finally:
            print_result(controller.uncrouch())


if __name__ == "__main__":
    main()
