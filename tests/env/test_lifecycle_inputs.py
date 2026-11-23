"""Input isolation across map loads without changing per-action modes."""

from types import SimpleNamespace

import pytest

from pbench.control import ActionExecutor, GameController
from pbench.env.benchmark.config import PortalBenchEnvConfig
from pbench.env.benchmark.environment import PortalBenchEnv
from pbench.env.benchmark.record import BenchmarkRecord


@pytest.mark.parametrize("respawn", [False, True])
def test_world_load_clears_physical_and_console_inputs_before_and_after_ready(
    tmp_path, respawn,
):
    calls = []
    held = {"w", "mouse1"}
    # Console-generated movement can remain latched after keyboard key_up.
    latched = {"forward", "back", "moveleft", "moveright", "jump", "duck",
               "use", "attack", "attack2", "zoom"}

    def release_all(exclude=()):
        held.intersection_update(exclude)
        calls.append("physical_release")

    inputs = SimpleNamespace(
        release_all=release_all,
        start_duck=lambda: held.add("ctrl"),
    )

    def command(text):
        for part in text.split(";"):
            latched.discard(part.strip().removeprefix("-"))
        calls.append("engine_release")

    console = SimpleNamespace(command=command, poll_events=lambda: [],
                              poll_raw_text=lambda: "")
    controller = GameController(inputs, console, ensure_vscript=False)
    controller.crouch()

    class Lifecycle:
        def __init__(self, record):
            self.record = record

        def load(self, *args, **kwargs):
            assert not held and not latched
            assert not controller.persistent_input_keys()
            calls.append("load")
            # Inputs arriving during loading must also be cleared before
            # observation, not just inputs inherited from the previous map.
            held.update({"w", "mouse1"})
            latched.add("back")
            controller.crouch()

        prepare_initial_session = load
        restore_after_player_death = load

    def pause():
        calls.append("pause")

    map_yaml = tmp_path / "map.yaml"
    map_yaml.write_text("map_id: test/input-reset\n", encoding="utf-8")
    env = PortalBenchEnv(
        SimpleNamespace(console=console, setpause=pause),
        PortalBenchEnvConfig(map_yaml=map_yaml),
        ActionExecutor(controller), lifecycle_factory=Lifecycle,
    )
    if respawn:
        env.record = BenchmarkRecord(map_id="test/input-reset")
        env.lifecycle = Lifecycle(env.record)
        env._restore_after_death()
    else:
        env.prepare(python_time_limit_seconds=20)

    assert not held and not latched
    assert not controller.persistent_input_keys()
    assert calls == ["physical_release", "engine_release", "load", "pause",
                     "physical_release", "engine_release"]

    # Subsequent ordinary action boundaries still preserve intentional crouch.
    controller.crouch()
    env.action_executor.release_inputs()
    assert held == {"ctrl"}
    assert controller.persistent_input_keys() == frozenset({"ctrl"})
    assert calls.count("engine_release") == 2


def test_prepare_does_not_load_world_when_engine_input_reset_fails(tmp_path):
    def command(_text):
        raise TimeoutError("input reset was not acknowledged")

    class Lifecycle:
        def __init__(self, record):
            pass

        def prepare_initial_session(self, *args, **kwargs):
            pytest.fail("map must not load after a failed input reset")

    map_yaml = tmp_path / "map.yaml"
    map_yaml.write_text("map_id: test/input-reset\n", encoding="utf-8")
    env = PortalBenchEnv(
        SimpleNamespace(console=SimpleNamespace(command=command)),
        PortalBenchEnvConfig(map_yaml=map_yaml), None,
        lifecycle_factory=Lifecycle,
    )
    with pytest.raises(TimeoutError, match="input reset was not acknowledged"):
        env.prepare(python_time_limit_seconds=20)
