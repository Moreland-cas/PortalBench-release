"""Small, explicit paired comparisons without a separate comparison registry."""
from pathlib import Path

from pbench.experiments.batch import read_json, scan_batch
from pbench.experiments.registry import read_meta, _data_roots


def selection_identity(selection: dict) -> dict:
    """Compare selected execution identities; paths and hashes are audit metadata."""
    return {name: {key: chosen[key] for key in ("attempt", "run_id")}
            for name, chosen in selection.items()}


def compare_batches(left: Path, right: Path, *, common_maps: bool = False) -> dict:
    inputs, data = [], []
    budgets, scorings, profiles, clocks = [], [], [], []
    for directory in (left, right):
        meta = read_meta(directory)
        if not meta or meta.get("batch_version") != 1:
            raise ValueError(f"not a composed batch: {directory}")
        path = directory / "results.json"
        if not path.is_file():
            raise ValueError(f"evaluate batch first: {meta['id']}")
        results = read_json(path)
        if (not results.get("complete") or
                set(results.get("selection", {})) != {item["map"] for item in meta["maps"]}):
            raise ValueError(f"stale or incomplete results; evaluate again: {meta['id']}")
        # Lightweight completed records are comparable on machines without
        # raw data. If any attempts are available, verify freshness against them.
        if any(any((root / "maps").glob("*/attempt-*")) for root in _data_roots(directory)):
            state = scan_batch(directory, meta)
            if not state["complete"]:
                raise ValueError(f"incomplete batch: {meta['id']}")
            if selection_identity(results.get("selection", {})) != selection_identity(state["selection"]):
                raise ValueError(f"stale results; evaluate again: {meta['id']}")
        rows = {row["map"]: row for row in results["runs"]}
        if len(rows) != len(meta["maps"]):
            raise ValueError("result map identities are missing or duplicated")
        if all("map_id" in item for item in meta["maps"]) and set(rows) != {item["map_id"] for item in meta["maps"]}:
            raise ValueError("result maps do not match the frozen batch")
        data.append(rows)
        budgets.append((meta["time_limit_seconds"], meta.get("max_interactions"), meta.get("max_model_calls")))
        profiles.append(meta.get("benchmark_profile"))
        clocks.append(meta["config"]["run"]["count_agent_time"])
        scorings.append((results.get("schema_version"),
                         results["summary"].get("progress", {}).get("aggregation"),
                         sorted({row.get("progress_semantics", "") for row in rows.values()})))
        inputs.append({"id": meta["id"],
                       "components": meta["components"]})
    if budgets[0] != budgets[1]:
        raise ValueError("budgets differ; use a dedicated budget-sensitivity analysis")
    if profiles[0] != profiles[1] or clocks[0] != clocks[1]:
        raise ValueError("benchmark profile or time-counting semantics differ")
    if scorings[0] != scorings[1]:
        raise ValueError("evaluation versions differ; re-evaluate with one scoring version")
    keys = set(data[0]) & set(data[1])
    if not keys or (not common_maps and set(data[0]) != set(data[1])):
        raise ValueError("map sets differ; explicitly use --common-maps for their intersection")
    summaries = []
    for rows in data:
        chosen = [rows[key] for key in sorted(keys)]
        if any(row.get("progress_total") is None or row["progress_total"] <= 0 or
               row.get("progress_prefix") is None for row in chosen):
            raise ValueError("missing progress numerators/denominators")
        summaries.append({"progress": sum(row["progress_prefix"] for row in chosen) /
                          sum(row["progress_total"] for row in chosen),
                          "completion_rate": sum(bool(row["completed"]) for row in chosen) / len(chosen)})
    if any(data[0][key]["progress_total"] != data[1][key]["progress_total"] for key in keys):
        raise ValueError("map progress denominators differ")
    return {"inputs": inputs, "n_maps": len(keys), "maps": sorted(keys),
            "common_maps": common_maps, "budget": budgets[0], "scoring": scorings[0],
            "left": summaries[0], "right": summaries[1],
            "right_minus_left": {key: summaries[1][key] - summaries[0][key] for key in summaries[0]}}
