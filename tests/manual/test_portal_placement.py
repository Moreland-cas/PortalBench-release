"""Execute isolated portal placement regressions in a running Portal 2 VM.

No live modules, entities, map state, or input are changed. The temporary
namespace replaces entity access with fakes before compiling production code.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import socket
import time
import uuid

from pbench.maps.core.squirrel import to_squirrel_literal


def build_runner(repo: Path, namespace: str, *, portal_source: str | None = None) -> str:
    def isolate(code: str) -> str:
        code = re.sub(r'^IncludeScript\([^\n]*\);\s*$', '', code, flags=re.MULTILINE)
        code = re.sub(r'(?<![\w.])(?:::)?Entities\.', '::PBench.Test.Entities.', code)
        code = re.sub(r'(?<![\w.])EntFireByHandle\(', '::PBench.Test.Fire(', code)
        code = code.replace('"ppmod" in getroottable()', '"PPMod" in ::PBench.Test')
        code = re.sub(r'\bppmod\b', '::PBench.Test.PPMod', code)
        return code.replace("PBench", namespace)

    tests = (repo / "tests/manual/portal_placement.nut").read_text(encoding="utf-8")
    prelude, checks = tests.split("// PRODUCTION_MODULES", 1)
    chunks = [isolate(prelude), "try {"]
    portal = ""
    snapshot_code = ""
    for name in ("core", "device/plane", "device/portal", "device/portal_snapshot",
                 "task/predicate_expr"):
        source = ((repo / "vscripts/pbench" / (name + ".nut")).read_text(encoding="utf-8")
                  if name != "device/portal" or portal_source is None else portal_source)
        code = isolate(source)
        if name == "device/portal":
            portal = code
        if name == "device/portal_snapshot":
            snapshot_code = code
        chunks.append(f"compilestring({to_squirrel_literal(code)})();")
    reload_code = portal + "\n" + snapshot_code
    chunks.append(f"::{namespace}.Test.ReloadPortal <- compilestring({to_squirrel_literal(reload_code)});")
    chunks.append(isolate(checks))
    snapshot = (repo / "vscripts/pbench/debug/portal_snapshot_tests.nut").read_text(encoding="utf-8")
    chunks.append(f"compilestring({to_squirrel_literal(isolate(snapshot))})();")
    chunks += [f"}} catch(e) {{ delete ::{namespace}; throw e; }}",
               f'delete ::{namespace}; printl("__PORTAL_PLACEMENT_CLEANUP_OK__");']
    return "\n".join(chunks)


def execute(runner: str, game_vscripts: Path, port: int) -> str:
    checker = game_vscripts / ("pbench_placement_test_" + uuid.uuid4().hex + ".nut")
    marker = "__PLACEMENT_END_" + uuid.uuid4().hex + "__"
    with checker.open("x", encoding="utf-8") as handle:
        handle.write(runner)
    try:
        # Netconsole broadcasts Workbench's command markers to every client.
        # A unique completion marker avoids competing for its sequence IDs.
        with socket.create_connection(("127.0.0.1", port), timeout=3) as console:
            console.settimeout(0.25)
            console.sendall(("script_execute " + checker.stem + "\r\necho " + marker + "\r\n").encode())
            output = ""
            deadline = time.monotonic() + 10
            while marker not in output and time.monotonic() < deadline:
                try:
                    chunk = console.recv(65536)
                    if not chunk:
                        break
                    output += chunk.decode(errors="replace")
                except socket.timeout:
                    pass
            return output
    finally:
        checker.unlink()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game-vscripts", type=Path, required=True)
    parser.add_argument("--port", type=int, default=2000)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[2]
    output_dir = args.output or repo / "artifacts" / ("portal-placement-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    output_dir.mkdir(parents=True, exist_ok=True)
    runner = build_runner(repo, "PBenchPlacementTest_" + uuid.uuid4().hex)
    (output_dir / "vm-check.nut").write_text(runner, encoding="utf-8")
    output = execute(runner, args.game_vscripts, args.port)
    (output_dir / "vm-output.txt").write_text(output, encoding="utf-8")
    print(output)
    for marker in ("__PORTAL_PLACEMENT_TESTS_PASS__", "__PBENCH_PORTAL_SNAPSHOT_TESTS_PASS__",
                   "__PORTAL_PLACEMENT_CLEANUP_OK__"):
        assert marker in output, output
    report = {"isolated_namespace": True, "live_modules_reloaded": False,
              "passed": [s for s in output.splitlines() if s.startswith("PASS ")]}
    (output_dir / "verification.json").write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
