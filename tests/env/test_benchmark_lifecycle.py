from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import json

import pytest

from pbench.env.benchmark.lifecycle import BenchmarkLifecycle
from pbench.env.benchmark.record import BenchmarkRecord
from pbench.eval.evaluate_one import evaluate_memory_run, group_family_keys, select_metric_fns
from pbench.eval.metrics import default_metric_fns
from pbench.eval.metrics.effort import compute_effort_metrics
from pbench.eval.metrics.information import compute_information_metrics
from pbench.eval.metrics.penalty import compute_penalty_metrics
from pbench.eval.metrics.progress import compute_progress_metrics
from pbench.eval.metrics.task import compute_task_metrics
from pbench.eval.session_loader import build_eval_context_from_memory, session_record_from_payload


def test_elevator_wait_precedes_initialization_and_death_restore(monkeypatch):
    lifecycle = BenchmarkLifecycle(BenchmarkRecord(map_id="test/map"))
    calls = []
    monkeypatch.setattr(lifecycle, "run_transition",
                        lambda *a, **k: calls.append(("transition", k)))
    monkeypatch.setattr(lifecycle, "init_pbench",
                        lambda *a, **k: calls.append(("init", k)))
    lifecycle.prepare_initial_session(
        object(), source_map_id="test/map", map_timeout=20, poll=0.05,
        post_wait=0.5, init_timeout=30, setup_player_death=True,
        time_limit_seconds=300)
    assert [name for name, _ in calls] == ["transition", "init"]
    assert calls[0][1]["post_wait"] == 0.5  # run_transition enforces the minimum
    calls.clear()
    monkeypatch.setattr(lifecycle, "drain_console", lambda console: [])
    lifecycle.restore_after_player_death(
        type("Console", (), {"poll_raw_text": lambda self: ""})(),
        respawn_wait=0, load_timeout=20, load_poll=0.05,
        mapspawn_event_type="mapspawn_ready", setup_player_death=True,
        init_timeout=30, init_poll=0.05, time_limit_seconds=300)
    assert [name for name, _ in calls] == ["transition", "init"]
    assert calls[0][1]["post_wait"] == 5.0


def test_mapspawn_transition_enforces_five_second_wait(monkeypatch):
    from types import SimpleNamespace
    from pbench.env.benchmark import lifecycle as module
    lifecycle = BenchmarkLifecycle(BenchmarkRecord(map_id="test/map"))
    calls = []
    monkeypatch.setattr(lifecycle, "wait_for_event_type",
                        lambda *a, **k: calls.append("mapspawn") or {})
    monkeypatch.setattr(module.time, "sleep", lambda seconds: calls.append(seconds))
    console = SimpleNamespace(send=lambda command: calls.append(command))
    lifecycle.run_transition(console, "map test/map", post_wait=0,
                             clear_before_send=False, disable_autosave=False)
    assert calls == ["map test/map", "mapspawn", 5.0]


def test_session_records_seen_once_and_starts_new_life_on_death():
    session = BenchmarkRecord(map_id="workshop/test_map", run_id="run-1")
    first = session.apply_event(
        {"event_type": "seen", "seen_entity": "cube-1", "life_time": 1.0}
    )
    session.apply_event(
        {"event_type": "seen", "seen_entity": "cube-1", "life_time": 2.0}
    )
    death = session.apply_event(
        {"event_type": "player_death", "life_time": 5.0, "extra": "kept"}
    )
    assert first["event_idx"] == 0
    assert session.lives[0].seen == ["cube-1"]
    assert session.lives[0].time_end == 5.0
    assert session.lives[0].events[-1]["extra"] == "kept"
    assert death["ended_life"] is True
    assert session.current_life_id == 1
    assert session.seen_across_lives == ("cube-1",)
    session.apply_event({"event_type": "seen", "seen_entity": "cube-2"})
    session.apply_event({"event_type": "seen", "seen_entity": "cube-1"})
    assert session.seen_across_lives == ("cube-1", "cube-2")
    assert BenchmarkRecord(map_id=session.map_id).seen_across_lives == ()


def test_restore_seen_sets_done_without_replaying_events_or_opening_gate():
    script = (Path(__file__).parents[2] / "vscripts/pbench/task/seen.nut").read_text(encoding="utf-8")
    restore = script.split("::PBench.Seen.RestoreDone <- function", 1)[1].split(
        "::PBench.Seen.SpecVisibility <- function", 1
    )[0]
    assert "::PBench.Seen.FindSpec(targetname)" in restore
    assert 'if (spec == null) throw' in restore
    assert "::PBench.Seen.Done.rawset(spec.id, true);" in restore
    assert "GateOpened" not in restore
    assert "Mark(" not in restore and "Dispatch(" not in restore
    tick = script.split("::PBench.Seen.Tick <- function", 1)[1]
    assert tick.index("::PBench.Seen.Done[id]") < tick.index("::PBench.Seen.SpecVisibility(")


def test_session_ignores_runtime_control_events_but_stores_timeout():
    session = BenchmarkRecord(map_id="workshop/test_map", run_id="run-1")
    ignored = session.apply_event(
        {"event_type": "mapspawn_ready", "life_time": 0.0}
    )
    ready = session.apply_event(
        {"event_type": "pbench_ready", "life_time": 0.1, "tick_count": 1}
    )
    timeout = session.apply_event({"event_type": "time_is_up", "life_time": 60.0})
    assert ignored["ignored"] is True
    assert ready["ignored"] is True
    assert len(session.current_life.events) == 1
    assert timeout["control"] is True
    assert session.current_life.events[0]["event_type"] == "time_is_up"


def test_session_init_can_omit_vscript_time_limit():
    lifecycle = BenchmarkLifecycle(BenchmarkRecord(map_id="test"))

    literal = lifecycle._init_options_literal(
        setup_player_death=True,
        time_limit_seconds=None,
        initial_play_time_seconds=0.0,
    )

    assert "time_limit_seconds = null" in literal
    assert "initial_play_time_seconds" in literal


def test_session_init_dispatches_active_when_gates_to_map_loader():
    from pbench.maps.core.map_spec import normalize_map_spec

    class Console:
        def __init__(self):
            self.ready = False
            self.delivered = False
            self.commands = []

        def command(self, command, **_kwargs):
            self.commands.append(command)
            if "PBench.Bootstrap.FinishInit()" in command:
                self.ready = True
            return ""

        def poll_events(self):
            if not self.ready or self.delivered:
                return []
            self.delivered = True
            return [
                {
                    "event_type": "pbench_ready",
                    "life_time": 0.01,
                    "player_view_ready": True,
                    "tick_count": 1,
                    "tick_loop_started": True,
                }
            ]

        def poll_raw_text(self):
            return ""

    spec = normalize_map_spec(
        {
            "map_id": "workshop/test_map",
            "entities": {
                "cube": {
                    "targetname": "cube-1",
                    "classname": "prop_weighted_cube",
                    "active_when": "!(pedestal-1, IsPressed)",
                },
                "pedestal": {
                    "targetname": "pedestal-1",
                    "classname": "prop_button",
                },
                "fizzler_field": {
                    "targetname": "barrierhazard1_brush",
                    "classname": "trigger_portal_cleanser",
                    "active_when": "!((pedestal-1, IsPressed) recent 3)",
                },
                "exit_barrier": {
                    "targetname": "barrierhazard2_brush",
                    "classname": "trigger_hurt",
                    "active_when": "(progress, IsDone, 1)",
                },
            },
            "geometry": {
                "gel_wall": {
                    "type": "plane",
                    "corner": [0.0, 0.0, 0.0],
                    "u_corner": [128.0, 0.0, 0.0],
                    "v_corner": [0.0, 128.0, 0.0],
                    "active_when": False,
                },
            },
        },
        map_id="workshop/test_map",
    )
    session = BenchmarkRecord(map_id="workshop/test_map")
    session.freeze_map_spec(spec)
    lifecycle = BenchmarkLifecycle(session)
    console = Console()

    lifecycle.init_pbench(console, timeout=0.1, poll=0.0, time_limit_seconds=None)

    entity_commands = [
        command for command in console.commands
        if "RegisterEntityClassSpec" in command and "cube-1" in command
    ]
    assert len(entity_commands) == 1
    assert 'active_when = ["not", ["pedestal-1", "IsPressed"]]' in entity_commands[0]
    fizzler_commands = [
        command for command in console.commands
        if "RegisterEntityClassSpec" in command and "barrierhazard1_brush" in command
    ]
    assert len(fizzler_commands) == 1
    assert 'active_when = ["not", ["recent", 3.0, ["pedestal-1", "IsPressed"]]]' in fizzler_commands[0]
    progress_gate_commands = [
        command for command in console.commands
        if "RegisterEntityClassSpec" in command and "barrierhazard2_brush" in command
    ]
    assert len(progress_gate_commands) == 1
    assert 'active_when = ["progress", "IsDone", "1"]' in progress_gate_commands[0]
    geometry_commands = [
        command for command in console.commands
        if "RegisterGeometrySpec" in command and "gel_wall" in command
    ]
    assert len(geometry_commands) == 1
    assert "active_when = false" in geometry_commands[0]


def test_active_when_gating_wired_across_vscripts():
    root = Path(__file__).parents[2] / "vscripts" / "pbench"
    bootstrap = (root / "bootstrap.nut").read_text(encoding="utf-8")
    loader = (root / "map" / "loader.nut").read_text(encoding="utf-8")
    runtime = (root / "runtime.nut").read_text(encoding="utf-8")
    gating = (root / "task" / "gating.nut").read_text(encoding="utf-8")
    segmentation = (root / "control" / "segmentation.nut").read_text(encoding="utf-8")
    seen = (root / "task" / "seen.nut").read_text(encoding="utf-8")

    assert '"pbench/task/gating"' in bootstrap
    # Both entity and geometry registration paths feed the gate registry.
    assert "::PBench.Gating.Register(entitySpec.targetname, entitySpec.active_when)" in loader
    assert "::PBench.Gating.Register(targetname, geometrySpec.active_when)" in loader
    # Gates bind only after every entity has been registered...
    finish = loader.split("::PBench.MapLoader.FinishSpec <- function", 1)[1]
    assert finish.index("::PBench.MapEntity.BindAll()") < finish.index("::PBench.Gating.Bind()")
    # ...are resampled on every runtime tick after progress, so a gate
    # referencing (progress, IsDone, id) flips in the tick the milestone
    # completes...
    tick = runtime.split("::PBench.Runtime.Tick <- function", 1)[1]
    assert tick.index("::PBench.Progress.Tick()") < tick.index("::PBench.Gating.Tick()")
    # ...and the per-life world reset drops stale gate state.
    reset = runtime.split("::PBench.Runtime.ResetAll <- function", 1)[1].split(
        "::PBench.Runtime.ResetRuntime <- function", 1
    )[0]
    assert "::PBench.Gating.Clear()" in reset
    # Every observation entry point consults the gate.
    assert segmentation.count("::PBench.Segmentation.GateOpen(targetname)") == 3
    seen_tick = seen.split("::PBench.Seen.Tick <- function", 1)[1]
    assert seen_tick.index("::PBench.Seen.SpecActive(spec)") < seen_tick.index(
        "::PBench.Seen.SpecVisibility("
    )
    # Fail-open contract: unresolved or failing predicates stay visible.
    assert "gate disabled (always visible)" in gating
    assert "return true;" in gating.split("::PBench.Gating.IsActive <- function", 1)[1]
    # The gate walker accepts every temporal operator the evaluator samples.
    assert 'if (head == "for" || head == "recent")' in gating
    # (progress, IsDone, id) references dispatch like device predicates.
    progress = (root / "task" / "progress.nut").read_text(encoding="utf-8")
    predicates = progress.split("::PBench.Progress.Predicate <- {", 1)[1].split(
        "};", 1
    )[0]
    assert "IsDone = function" in predicates
    assert "::PBench.Progress.IsDone(" in predicates
    entity_registry = (root / "map" / "entity_registry.nut").read_text(encoding="utf-8")
    get_root = entity_registry.split(
        "::PBench.MapEntity.GetPredicateRoot <- function", 1
    )[1].split("::PBench.MapEntity.Register <- function", 1)[0]
    assert 'targetname == "progress"' in get_root
    assert 'return "Progress";' in get_root
    assert get_root.index('targetname == "progress"') < get_root.index("GetClass(targetname)")


def test_session_init_waits_for_runtime_ready_and_preserves_first_tick_events():
    class Console:
        def __init__(self):
            self.ready = False
            self.delivered = False
            self.commands = []

        def command(self, command, **_kwargs):
            self.commands.append(command)
            if "PBench.Bootstrap.FinishInit()" in command:
                self.ready = True
            return ""

        def poll_events(self):
            if not self.ready or self.delivered:
                return []
            self.delivered = True
            return [
                {
                    "event_type": "seen",
                    "seen_entity": "initial-cube",
                    "life_time": 0.0,
                },
                {
                    "event_type": "pbench_ready",
                    "life_time": 0.01,
                    "player_view_ready": True,
                    "tick_count": 1,
                    "tick_loop_started": True,
                },
            ]

        def poll_raw_text(self):
            return ""

    session = BenchmarkRecord(map_id="test/map")
    lifecycle = BenchmarkLifecycle(session)
    console = Console()

    ready = lifecycle.init_pbench(
        console,
        timeout=0.1,
        poll=0.0,
        start_life=True,
        time_limit_seconds=None,
    )

    assert ready["event_type"] == "pbench_ready"
    assert ready["player_view_ready"] is True
    assert ready["tick_count"] == 1
    assert ready["tick_loop_started"] is True
    assert session.current_life.time_start == 0.0
    assert session.current_life.seen == ["initial-cube"]
    settings = console.commands[:console.commands.index("script_execute pbench/bootstrap")]
    assert {
        "sensitivity 3",
        "m_yaw 0.022",
        "fov_desired 90",
        "hud_quickinfo 0",
        "sv_player_collide_with_laser 0",
        "sv_autosave 0",
    }.issubset(settings)

    assert not any("RestoreDone" in command for command in console.commands)
    session.apply_event({"event_type": "player_death", "life_time": 1.0})
    # A new map has a fresh VScript runtime; initialization must reapply ConVars.
    console.ready = False
    console.delivered = False
    console.commands.clear()
    lifecycle.init_pbench(console, timeout=0.1, poll=0.0)
    restore = 'script PBench.Seen.RestoreDone("initial-cube")'
    assert console.commands.count(restore) == 1
    assert console.commands.index("script PBench.MapLoader.FinishSpec()") < console.commands.index(restore)
    assert console.commands.index(restore) < console.commands.index("script PBench.Bootstrap.FinishInit()")
    assert not any("RestoreTrigger" in command for command in console.commands)
    assert console.commands[:len(settings) + 1] == [
        *settings,
        "script_execute pbench/bootstrap",
    ]


def test_session_init_rejects_incomplete_runtime_ready_event():
    class Console:
        ready = False
        delivered = False

        def command(self, command, **_kwargs):
            if "PBench.Bootstrap.FinishInit()" in command:
                self.ready = True
            return ""

        def poll_events(self):
            if not self.ready or self.delivered:
                return []
            self.delivered = True
            return [
                {
                    "event_type": "pbench_ready",
                    "player_view_ready": True,
                    "tick_count": 0,
                    "tick_loop_started": True,
                }
            ]

        def poll_raw_text(self):
            return ""

    lifecycle = BenchmarkLifecycle(BenchmarkRecord(map_id="test/map"))
    with pytest.raises(RuntimeError, match="invalid pbench_ready event"):
        lifecycle.init_pbench(Console(), timeout=0.1, poll=0.0)


def test_map_transition_timeout_includes_command_and_recent_console():
    class Console:
        def command(self, _command, **_kwargs):
            return ""

        def send(self, _command):
            pass

        def poll_events(self):
            return []

        def poll_raw_text(self):
            return "CModelLoader::Map_IsValid: No such map"

    lifecycle = BenchmarkLifecycle(BenchmarkRecord(map_id="missing"))

    with pytest.raises(TimeoutError) as error:
        lifecycle.run_transition(
            Console(),
            "map pbench/missing",
            timeout=0.0,
            post_wait=0.0,
        )

    assert "map pbench/missing" in str(error.value)
    assert "No such map" in str(error.value)


def test_session_detects_final_progress(normalized_map_spec):
    session = BenchmarkRecord(
        map_id="workshop/test_map",
        run_id="run-1",
        map_spec=normalized_map_spec,
    )
    assert not session.is_stop_event(
        {"event_type": "progress", "progress_id": "entered"}
    )
    assert session.is_stop_event(
        {"event_type": "progress", "progress_id": "solved"}
    )


def test_session_save_json_round_trip(tmp_path):
    session = BenchmarkRecord(
        map_id="workshop/test_map",
        source_map_id="pbench/workshop/test_map",
        run_id="run-1",
        time_limit_seconds=90,
    )
    session.apply_event({"event_type": "event", "life_time": 1.0, "x": 2})
    path = tmp_path / "nested" / "events.json"
    session.save_json(path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["run"]["run_id"] == "run-1"
    assert payload["lives"][0]["events"][0]["x"] == 2


def test_session_normalization_builds_global_time_and_preserves_fields(
    successful_session_payload,
):
    session = session_record_from_payload(successful_session_payload)
    assert session.lives[0].global_start == 0.0
    assert session.lives[1].global_start == 10.0
    assert session.lives[1].events[-1].global_time == 16.0
    assert session.lives[0].events[-1].event["custom_field"] == "preserved"


@pytest.mark.parametrize(
    "payload",
    [
        {"lives": []},
        {"run": {}, "lives": "bad"},
        {
            "run": {"run_id": "", "map_id": "m", "time_limit_seconds": 1},
            "lives": [],
        },
    ],
)
def test_session_normalization_rejects_invalid_top_level_payload(payload):
    with pytest.raises((TypeError, ValueError)):
        session_record_from_payload(payload)


def test_task_and_progress_metrics_for_successful_run(
    successful_session_payload,
    normalized_map_spec,
):
    ctx = build_eval_context_from_memory(
        session_payload=successful_session_payload,
        map_spec=normalized_map_spec,
    )
    task = compute_task_metrics(ctx)
    progress = compute_progress_metrics(ctx)
    assert task.values == {
        "task/success": True,
        "task/tts_success_only": 16.0,
        "task/tts_capped": 16.0,
    }
    assert progress.values["progress/max_normalized"] == 1.0
    assert progress.values["progress/max_prefix"] == 2
    assert progress.series["progress/time_curve"][-1]["t"] == 16.0


def test_task_metric_caps_failed_run(
    failed_session_payload,
    normalized_map_spec,
):
    ctx = build_eval_context_from_memory(
        session_payload=failed_session_payload,
        map_spec=normalized_map_spec,
    )
    result = compute_task_metrics(ctx)
    assert result.values == {
        "task/success": False,
        "task/tts_success_only": None,
        "task/tts_capped": 60.0,
    }


def test_information_metric_counts_seen_and_trigger_coverage(
    successful_session_payload,
    normalized_map_spec,
):
    ctx = build_eval_context_from_memory(
        session_payload=successful_session_payload,
        map_spec=normalized_map_spec,
    )
    result = compute_information_metrics(ctx)
    assert result.values["information/seen_count"] == 1
    assert result.values["information/trigger_count"] == 1
    assert result.values["information/key_entity_seen_rate"] == 1.0
    assert result.values["information/key_entity_trigger_rate"] == 1.0


def test_effort_metric_uses_progress_event_integrals(
    successful_session_payload,
    normalized_map_spec,
):
    ctx = build_eval_context_from_memory(
        session_payload=successful_session_payload,
        map_spec=normalized_map_spec,
    )
    result = compute_effort_metrics(ctx)
    assert result.values["effort/path_to_progress/1"] == 12.0
    assert result.values["effort/view_to_progress/1"] == 5.0
    assert result.values["effort/path_to_progress/2"] == 30.0
    assert result.values["effort/view_to_progress/2"] == 10.0


def test_effort_metric_reports_missing_values(normalized_map_spec):
    payload = {
        "schema_version": 4,
        "run": {
            "run_id": "missing-effort",
            "map_id": "workshop/test_map",
            "time_limit_seconds": 10,
        },
        "lives": [
            {
                "life_id": 1,
                "time_end": 1,
                "events": [
                    {
                        "event_type": "progress",
                        "progress_id": "entered",
                        "life_time": 1,
                    }
                ],
            }
        ],
    }
    ctx = build_eval_context_from_memory(
        session_payload=payload,
        map_spec=normalized_map_spec,
    )
    result = compute_effort_metrics(ctx)
    assert "effort/path_to_progress/1" not in result.values
    assert len(result.diagnostics["effort_missing_values"]) == 2


def test_penalty_metric_tracks_death_portal_and_ignores_legacy_damage(
    successful_session_payload,
    normalized_map_spec,
):
    ctx = build_eval_context_from_memory(
        session_payload=successful_session_payload,
        map_spec=normalized_map_spec,
    )
    result = compute_penalty_metrics(ctx)
    assert result.values["penalty/death_count"] == 1
    assert result.values["penalty/portal_spawned_count"] == 1
    assert not any("damage" in key for key in result.values)
    assert all("damage_taken" not in point
               for point in result.series["penalty/first_progress_penalties"])
    assert result.values["penalty/portal_spawned@p1"] == 0
    assert result.values["penalty/portal_spawned@p2"] == 1


def test_penalty_metric_ignores_legacy_portal_spawned_event(
    successful_session_payload,
    normalized_map_spec,
):
    payload = deepcopy(successful_session_payload)
    portal_event = next(
        event
        for event in payload["lives"][0]["events"]
        if event.get("device") == "portal"
    )
    portal_event.clear()
    portal_event.update({"event_type": "portal_spawned", "life_time": 4.0})

    ctx = build_eval_context_from_memory(
        session_payload=payload,
        map_spec=normalized_map_spec,
    )
    result = compute_penalty_metrics(ctx)

    assert result.values["penalty/portal_spawned_count"] == 0


def test_evaluate_memory_run_builds_nested_session_only_records(
    successful_session_payload,
    normalized_map_spec,
):
    result = evaluate_memory_run(
        session_payload=successful_session_payload,
        map_spec=normalized_map_spec,
        metrics=("task", "progress", "effort"),
    )
    assert result.run_id == "run-success"
    assert "control_efficiency" not in result.records
    assert result.records["task"]["metrics"]["success"] is True
    assert result.records["progress"]["metrics"]["max_prefix"] == 2


def test_metric_selection_rejects_unknown_family():
    with pytest.raises(ValueError, match="unknown metric family"):
        select_metric_fns(("not-a-metric",))


def test_default_metrics_are_session_only():
    assert tuple(default_metric_fns()) == (
        "task",
        "progress",
        "information",
        "effort",
        "penalty",
    )


def test_group_family_keys_rejects_foreign_prefix():
    with pytest.raises(ValueError, match="does not belong"):
        group_family_keys({"progress/value": 1}, "task")
