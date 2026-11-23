"""Run isolated Squirrel regression checks using a running game's compiler.

python -m tests.manual.test_vscript_query_efficiency --game-vscripts <directory>
Does not reload live PBench modules, create game entities, or change the map.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import uuid

from pbench.env.console import PortalConsole
from pbench.maps.core.squirrel import to_squirrel_literal


MODULES = (
    "pbench/core.nut", "pbench/lib/source_entity.nut",
    "pbench/player/player_view.nut", "pbench/lib/visibility.nut",
    "pbench/lib/surface_visibility.nut", "pbench/control/api.nut",
    "pbench/control/segmentation.nut", "pbench/task/effort.nut",
    "pbench/device/volume.nut", "pbench/task/seen.nut",
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game-vscripts", type=Path, required=True)
    parser.add_argument("--port", type=int, default=2000)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[2]
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    output_dir = args.output or repo / "artifacts" / ("vscript-query-efficiency-" + stamp)
    output_dir.mkdir(parents=True, exist_ok=True)
    namespace = "PBenchQueryTest_" + uuid.uuid4().hex

    def isolate(code):
        code = re.sub(r'^IncludeScript\([^\n]*\);\s*$', '', code, flags=re.MULTILINE)
        code = re.sub(r'(?<![\w.])(?:::)?Entities\.', '::PBench.TestEntities.', code)
        code = code.replace("::TraceLine", "::PBench.TestTraceLine")
        code = re.sub(r'(?<![\w.])TraceLine\(', '::PBench.TestTraceLine(', code)
        code = re.sub(r'(?<![\w.])EntFireByHandle\(', '::PBench.TestEntFireByHandle(', code)
        return code.replace("PBench", namespace)

    chunks = []
    for i, module in enumerate(MODULES):
        code = (repo / "vscripts" / module).read_text(encoding="utf-8")
        chunks.append(f'compilestring({to_squirrel_literal(code)}); printl("__COMPILE_OK_{i}__");')
    chunks.append(f'::{namespace} <- {{Player={{}}, TestEntities={{}}, '
                  'TestTraceLine=function(a,b,c){return 1.0;}, '
                  'TestEntFireByHandle=function(a,b,c,d,e,f){throw "unexpected entity mutation";}};')
    chunks.append("try {")
    for module in MODULES:
        code = isolate((repo / "vscripts" / module).read_text(encoding="utf-8"))
        chunks.append(f'compilestring({to_squirrel_literal(code)})();')
    for test in ("vscript_query_efficiency.nut", "seen_surface_visibility.nut"):
        code = isolate((repo / "tests" / "manual" / test).read_text(encoding="utf-8"))
        chunks.append(f'compilestring({to_squirrel_literal(code)})();')
    chunks.append(f'}} catch(e) {{ delete ::{namespace}; throw e; }}')
    chunks.append(f'delete ::{namespace}; printl("__QUERY_TEST_CLEANUP_OK__");')
    runner = "\n".join(chunks)
    (output_dir / "vm-check.nut").write_text(runner, encoding="utf-8")
    checker = args.game_vscripts / ("pbench_query_check_" + uuid.uuid4().hex + ".nut")
    console = PortalConsole(port=args.port)
    created = False
    try:
        with checker.open("x", encoding="utf-8") as file:
            file.write(runner)
        created = True
        output = console.command("script_execute " + checker.stem, timeout=10)
        (output_dir / "vm-output.txt").write_text(output, encoding="utf-8")
        for i in range(len(MODULES)):
            assert f"__COMPILE_OK_{i}__" in output, output
        for marker in ("__QUERY_EFFICIENCY_TESTS_PASSED__", "__SEEN_SURFACE_TESTS_PASSED__",
                       "__QUERY_TEST_CLEANUP_OK__"):
            assert marker in output, output
        pose_line = next(line for line in output.splitlines() if line.startswith("__OPTIMIZED_POSE__"))
        pose = json.loads(pose_line.removeprefix("__OPTIMIZED_POSE__"))
        assert pose["ok"] and pose["view_ready"] and pose["eye_angles"] == [10, 20, 0]
        assert pose["right"] == [0, -1, 0] and pose["forward"] == [1, 0, 0]
        report = {"compiled_modules": list(MODULES), "isolated_namespace": True,
                  "query_efficiency_checks": "passed", "seen_surface_checks": "passed",
                  "pose": pose, "live_modules_reloaded": False, "port": args.port}
        (output_dir / "verification.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps({"ok": True, "report": str(output_dir / "verification.json")}, indent=2))
    finally:
        console.close()
        if created:
            checker.unlink()


if __name__ == "__main__":
    main()
