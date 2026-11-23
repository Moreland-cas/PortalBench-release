"""Shared console defaults for reproducible Portal environments."""

from pbench.profile import profile_section

# Ordered in benchmark_profile.yaml (game_cvars); document order is part of
# the profile hash, so keep edits there deliberate.
_GAME_CVARS = profile_section("game_cvars")


def configure_game_environment(pconsole, *, timeout: float = 5.0) -> None:
    """Apply fixed input, view, HUD, and gameplay settings synchronously."""
    commands = tuple(f"{name} {value}" for name, value in _GAME_CVARS.items())
    for command in commands:
        pconsole.command(command, timeout=timeout)
