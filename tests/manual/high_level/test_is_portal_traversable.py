"""Probe whether one colored portal belongs to a traversable pair."""

import time

from _live_game import live_controller, parser


def main() -> None:
    cli = parser("Check whether a blue or orange portal is traversable")
    cli.add_argument("color", choices=("blue", "orange"))
    cli.add_argument("--timeout", type=float, default=0.5)
    args = cli.parse_args()

    with live_controller(args) as controller:
        detector_before = controller.console.command(
            'script printl(Entities.FindByClassname(null,"func_portal_detector"))',
            timeout=1.0,
        ).strip()
        probe_start = time.monotonic()
        traversable = controller.is_portal_traversable(
            args.color,
            timeout_s=args.timeout,
        )
        probe_duration_ms = (time.monotonic() - probe_start) * 1000.0
        # Give the VScript output callback time to finish its final Destroy()
        # statement before checking for a leftover detector handle.
        time.sleep(0.05)
        detector_after = controller.console.command(
            'script printl(Entities.FindByClassname(null,"func_portal_detector"))',
            timeout=1.0,
        ).strip()
        print(f"portal_color: {args.color}")
        print(f"traversable: {'unknown' if traversable is None else str(traversable).lower()}")
        print(f"probe_duration_ms: {probe_duration_ms:.3f}")
        print(f"func_portal_detector_before_probe: {detector_before!r}")
        print(f"func_portal_detector_after_probe: {detector_after!r}")


if __name__ == "__main__":
    main()
