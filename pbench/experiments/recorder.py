"""Run-owned audit storage, independent of agent working memory."""
from datetime import datetime, timezone
import json
from pathlib import Path

from pbench.env.benchmark.task import ENV_PROTOCOL_VERSION
from pbench.io import to_jsonable, write_jsonl
from pbench.io.images import observation_frame_stem, save_obs


class RunRecorder:
    """Archive observations and diagnostics for evaluation and replay only."""

    def __init__(self, run_dir: Path, run_id: str):
        self.run_dir = run_dir
        self.run_id = run_id
        self.log_path = run_dir / "decisions.jsonl"
        self.log_fp = self.log_path.open("x", encoding="utf-8", buffering=1)
        self.record_count = 0

    def write(self, record):
        self.record_count += 1
        record = dict(record)
        from pbench.paths import relative_reference
        for key in ("obs_path", "log_path", "session_path"):
            if record.get(key):
                record[key] = relative_reference(record[key], self.run_dir)
        if record.get("map_yaml"):
            record["map_yaml"] = relative_reference(Path(record["map_yaml"]), self.run_dir)
        write_jsonl(self.log_fp, {
            "record_id": self.record_count,
            "schema_version": ENV_PROTOCOL_VERSION,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            **record, "run_id": self.run_id,
        })
        self.log_fp.flush()

    def save_image(self, observation):
        return save_obs(observation.image, self.run_dir / "rgb_images",
                        observation.life_id, observation.env_step)

    def save_perception(self, observation):
        segmentation = observation.segmentation
        if segmentation is None:
            return
        path = self.run_dir / "perception" / (
            observation_frame_stem(observation.life_id, observation.env_step)
            + ".perception.json")
        if path.exists():
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(to_jsonable(segmentation), ensure_ascii=False),
                            encoding="utf-8")
        except Exception as exc:
            print(f"Warning: Failed to save perception at life {observation.life_id} "
                  f"step {observation.env_step}: {exc}")

    def close(self):
        self.log_fp.close()
