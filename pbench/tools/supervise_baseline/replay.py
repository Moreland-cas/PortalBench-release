"""Read-only conversation replay without attaching to Portal or calling models."""
from __future__ import annotations

import argparse
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

from pbench.tools.supervise_baseline.server import SupervisedRunState, make_handler


DEFAULT_REPLAY_PORT = 8771


class ReplayState(SupervisedRunState):
    def __init__(self, run_dir):
        run_dir = Path(run_dir).resolve()
        if not (run_dir / "decisions.jsonl").is_file():
            raise FileNotFoundError(run_dir / "decisions.jsonl")
        run = SimpleNamespace(log_path=run_dir / "decisions.jsonl", run_dir=run_dir)
        super().__init__(run, None)

    def snapshot(self):
        records = self.history()
        start = next((item for item in records if item["type"] == "run_start"), {})
        observations = [item for item in records if item["type"] == "observation"]
        observation = observations[-1] if observations else None
        summary = next((item for item in reversed(records) if item["type"] == "run_end"), None)
        game_time = (observation or {}).get("game_time_seconds", 0)
        elapsed = (observation or {}).get("elapsed_seconds", 0)
        return {"read_only": True, "phase": "replay", "busy": None, "last_error": None,
                "method": start.get("method"), "goal": start.get("goal"),
                "control_mode": start.get("control_mode", "high_only"),
                "map_yaml": start.get("map_yaml"), "run_dir": str(self.run.run_dir),
                "completed": bool((summary or {}).get("completed")), "timed_out": False,
                "stopped": False, "game_time_seconds": game_time, "elapsed_seconds": elapsed,
                "remaining_seconds": max(0, start.get("time_limit_seconds", 600) - elapsed),
                "agent_time_seconds": (summary or {}).get("agent_time_seconds", 0),
                "observation": observation, "decision": None, "summary": summary}

    def agent_protocol(self):
        start = next((item for item in self.history() if item["type"] == "run_start"), {})
        return {"task": start.get("goal"), "control_mode": start.get("control_mode"),
                "schema_version": start.get("schema_version"),
                "observation_policy": start.get("observation_policy"),
                "method_system_prompt": start.get("method_system_prompt")}


def replay_handler(state):
    base = make_handler(state)

    class Handler(base):
        def do_POST(self):
            self._json({"error": "Replay is read-only."}, 405)

        def do_GET(self):
            if self.path == "/api/action-catalog":
                self._json([])
                return
            super().do_GET()

    return Handler


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    # Keep replay separate from the Map Workbench, whose public default is 8769.
    parser.add_argument("--port", type=int, default=DEFAULT_REPLAY_PORT)
    return parser


def main():
    args = build_parser().parse_args()
    state = ReplayState(args.run_dir)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), replay_handler(state))
    print(f"Read-only replay: http://127.0.0.1:{args.port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
