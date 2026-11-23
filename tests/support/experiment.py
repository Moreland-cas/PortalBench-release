"""Deterministic runtime and environment doubles for experiment tests."""
import numpy as np
from pbench.harnesses.base import HarnessConfig as AgentConfig
from pbench.experiments.run_config import EnvironmentConfig, ExperimentConfig, RunLoopConfig
from pbench.control import ControlResult
from pbench.env.benchmark.observation import AgentObservation
from pbench.env.benchmark.record import BenchmarkRecord

class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class Controller:
    def __init__(self, events):
        self.calls = []
        self.events = events

    def turn(self, direction, degrees):
        self.calls.append(("turn", direction, degrees))
        return ControlResult(True, "turned")

    def get_scene_perception(self, image_size, include_volumes=False,
                             include_layout=False):
        self.events.append(("capture", "segmentation"))
        self.calls.append(("get_scene_perception", image_size, include_volumes,
                           include_layout))
        return {
            "snapshot_id": f"obs-{len(self.calls)}",
            "image_size": list(image_size),
            "player_velocity": [0, 0, 0],
            "head_pose": {"position": [0, 0, 64], "forward": [1, 0, 0], "up": [0, 0, 1]},
            "horizontal_fov_degrees": 106.260205,
            "vertical_fov_degrees": 73.739795,
            "objects": [],
        }


class Console:
    def __init__(self, events):
        self.events = events
        self.paused = False
        self.game_time = 10.0

    def command(self, command, **kwargs):
        if "__PBENCH_SUPERVISED_TIME__" in command:
            self.events.append(("verify", "time"))
            if not self.paused:
                self.game_time += 0.015
            return f"__PBENCH_SUPERVISED_TIME__{self.game_time:.9f}"
        self.events.append(("console", command))
        for part in command.split(";"):
            if part.strip() == "gameui_hide":
                self.paused = False
            elif part.strip() == "setpause":
                self.paused = True
        return ""


class Runtime:
    def __init__(self):
        self.events = []
        self.controller = Controller(self.events)
        self.console = Console(self.events)
        self.closed = False

    def create_game_controller(self, *, ensure_vscript=True):
        self.ensure_vscript = ensure_vscript
        return self.controller

    def activate_window(self):
        self.events.append(("window", "activate"))

    def setpause(self):
        self.console.command("setpause")

    def close(self):
        self.closed = True


class AgentEnvironment:
    def __init__(self, runtime, config, executor, clock):
        self.runtime = runtime
        self.executor = executor
        self.clock = clock
        self.completed = False
        self.record = BenchmarkRecord(map_id="test/supervised")
        self.step_count = 0

    def prepare(self, *, python_time_limit_seconds, run_id=None):
        self.record.time_limit_seconds = python_time_limit_seconds
        return self.record

    def configure_time_sources(self, **sources):
        self.time_sources = sources

    def observe(self, **values):
        self.runtime.events.append(("capture", "rgb"))
        return AgentObservation(
            image=np.zeros((4, 6, 3), dtype=np.uint8),
            console_delta="controller feedback" if self.step_count else "",
            **values,
        )

    def step(self, action, *, remaining_seconds=None, resolved=None):
        self.clock.now += 2.0
        self.step_count += 1
        result = self.executor.execute(action, remaining_seconds=remaining_seconds)
        self.completed = True
        return result

    def finish(self, elapsed_seconds, output_path):
        self.record.end_current_life(elapsed_seconds, append_next=False)
        self.record.save_json(output_path)
        return output_path


def make_config(tmp_path):
    return ExperimentConfig(
        runtime_config=tmp_path / "runtime.yaml",
        environment=EnvironmentConfig(map_yaml=tmp_path / "map.yaml"),
        agent=AgentConfig(method="fake", goal="solve the chamber"),
        run=RunLoopConfig(
            time_limit_seconds=600.0,
            count_agent_time=False,
            output_dir=tmp_path,
        ),
    )
