"""Synthetic perception wire responses shared by control tests."""
import copy
import json
from itertools import product
import pytest
from pbench.control import SUPPORTED_INSTANCE_CLASSNAMES


def batch(*items, error=None):
    lines = ["__PBENCH_INSTANCE_BBOX_BEGIN__"]
    lines.extend("__PBENCH_INSTANCE_BBOX_INSTANCE__" + json.dumps(item) for item in items)
    if error:
        lines.append("__PBENCH_INSTANCE_BBOX_ERROR__" + json.dumps({"error": error}))
    return "\n".join([*lines, "__PBENCH_INSTANCE_BBOX_END__"])



def box(x=100):
    return [list(p) for p in product((x, x + 20), (-10, 10), (-10, 10))]



def entity(index=42, classname="prop_button", policy="static", revision=1, corners=None,
           model="models/props/placeholder.mdl", targetname=None):
    return dict(entity_index=index, classname=classname,
                targetname=f"entity-{index}" if targetname is None else targetname,
                policy=policy, revision=revision, model=model,
                corners=box() if corners is None else corners)



def plane(index=1_000_000):
    return dict(entity_index=index, classname="pbench_plane", targetname="portal_surface",
                synthetic=True, policy="static", revision=1, corners=box())



def volume(index=1_000_000):
    return dict(entity_index=index, classname="pbench_volume", targetname="volume_checkpoint",
                synthetic=True, policy="static", revision=1, corners=box())



class ObservationConsole:
    def __init__(self):
        self.entities = [entity()]
        self.volumes = []
        self.epoch = "map-epoch"
        self.generation = 1
        self.commands = []
        self.fail = None
        self.mutate = None
        self.visible_mask = 255
        # Seen-gate model: while closed, a scene snapshot collapses to the
        # gate door -- or only marks the others gate_hidden when the caller
        # requested the whole-scene layout (VScript Begin's fifth argument).
        self.gate_open = True
        self.gate_door_index = None

    def command(self, command, **kwargs):
        assert len(command.encode("utf-8")) < 512
        method, args = command.removeprefix("script PBench.Segmentation.").split("(", 1)
        args = json.loads("[" + args[:-1] + "]")
        self.commands.append((method, args))
        if self.fail == method:
            return batch(error="scene registry changed during segmentation")
        if method == "Begin":
            scene, class_ids, token = args[0], args[1], args[2]
            include_volumes = args[3]
            include_layout = args[4] if len(args) > 4 else False
            classes = [SUPPORTED_INSTANCE_CLASSNAMES[index] for index in class_ids]
            self.selected = [item for item in self.entities if item["classname"] in classes]
            if include_volumes:
                self.selected = self.selected + copy.deepcopy(self.volumes)
            if scene and not self.gate_open:
                entrance = next((item for item in self.selected
                                 if item.get("entity_index") == self.gate_door_index
                                 and not item.get("synthetic")), None)
                if include_layout:
                    for item in self.selected:
                        if item is not entrance:
                            item["gate_hidden"] = True
                else:
                    self.selected = [entrance] if entrance is not None else []
            items = [dict(snapshot_id=token, epoch=self.epoch, generation=self.generation,
                          count=len(self.selected), time=10, eye=[0, 0, 0], player_velocity=[0, 0, 0],
                          forward=[1, 0, 0], right=[0, -1, 0], up=[0, 0, 1], fov=90)]
        elif method == "Read":
            _, start, count, known = args
            items = copy.deepcopy(self.selected[start:start + count])
            for item in items:
                if item["policy"] == "static" and item["revision"] <= known:
                    item.pop("corners", None)
        elif method == "Trace":
            items = [dict(entity_index=index, visible_mask=((1 << len(points)) - 1) & self.visible_mask)
                     for index, points in args[1]]
        else:
            items = []
        if self.mutate:
            items = self.mutate(method, items)
        return batch(*items)



@pytest.fixture
def observation(controller, monkeypatch):
    console = ObservationConsole()
    controller.console = console
    monkeypatch.setattr(controller, "_wait_for_player_view_ready", lambda: None)
    return controller, console
