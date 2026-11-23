"""Read-only entity protocol smoke check against a running Portal netconsole."""

import argparse
import json

from pbench.control import EntityRef, GameController
from pbench.control.grounded_control import GroundedController
from pbench.env.console import PortalConsole


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=2000)
    args = parser.parse_args()
    console = PortalConsole(port=args.port, dbg=False)
    try:
        for script in ("api", "segmentation"):
            output = console.command(f"script_execute pbench/control/{script}")
            if "error" in output.lower():
                raise RuntimeError(output)
        controller = GroundedController(GameController(object(), console, ensure_vscript=False))
        index = int(console.command("script printl(GetPlayer().entindex())").strip())
        assert controller.get_entity_classname(EntityRef(entity_index=index)) == "player"
        snapshot = controller.get_perception((1280, 720))
        assert snapshot["objects"], "Need visible entities for a meaningful protocol check"
        for item in snapshot["objects"]:
            identity = item["entity_info"]
            assert "targetname" in identity and "target_name" not in identity
            assert controller.get_entity_classname(identity) == identity["prop_class"]
        print(json.dumps({"objects_checked": len(snapshot["objects"]), "protocol": "targetname"}))
    finally:
        console.close()


if __name__ == "__main__":
    main()
