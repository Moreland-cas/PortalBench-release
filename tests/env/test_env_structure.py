"""Canonical environment API structure."""

from pbench.env.benchmark import (
    BenchmarkLifecycle,
    PortalBenchEnv,
    PortalBenchEnvConfig,
)
from pbench.env.benchmark.lifecycle import DEFAULT_MAP_SPEC_TEMPLATE
from pbench.env.window import PortalWindowController
from pbench.env.runtime import PortalRuntime


def test_canonical_environment_api_is_available():
    assert PortalRuntime.__name__ == "PortalRuntime"
    assert PortalWindowController.__name__ == "PortalWindowController"
    assert PortalBenchEnv.__name__ == "PortalBenchEnv"
    assert PortalBenchEnvConfig.__name__ == "PortalBenchEnvConfig"
    assert BenchmarkLifecycle.__name__ == "BenchmarkLifecycle"


def test_benchmark_controller_resolves_the_repository_map_template():
    assert DEFAULT_MAP_SPEC_TEMPLATE.is_file()


def test_configure_game_environment_captures_a_clean_view():
    from pbench.env.settings import configure_game_environment

    sent = []

    class FakeConsole:
        def command(self, command, *, timeout=None):
            sent.append(command)

    configure_game_environment(FakeConsole())

    assert "developer 0" in sent
    assert "con_notifytime 0" in sent
    assert "closecaption 0" in sent
    assert "gameinstructor_enable 0" in sent
    assert "sv_cheats 1" in sent
    assert "sv_cheats 0" not in sent
    assert "fps_max 60" in sent
