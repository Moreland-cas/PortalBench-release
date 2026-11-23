"""Tests for the detector-backed portal truth monitor and probe helpers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pbench.control.grounded_control import portal as portal_ext
from pbench.control.grounded_control.portal_snapshot import PortalSnapshotClient, SNAPSHOT_MARKER

REPO_ROOT = Path(__file__).resolve().parents[2]
VSCRIPTS = REPO_ROOT / "vscripts" / "pbench"


class FakeConsole:
    def __init__(self):
        self.commands = []
        self.raw_text = ""

    def command(self, command, timeout=None):
        self.commands.append(command)
        return self.raw_text

    def send(self, command):
        self.commands.append(command)

    def poll_raw_text(self):
        return self.raw_text


class FakeController:
    def __init__(self):
        self.console = FakeConsole()

    def _extract_json(self, output):
        return json.loads(output)

    def _debug(self, message):
        pass


@pytest.fixture()
def controller():
    return FakeController()


def test_scan_portals_parses_live_scan_payload(controller):
    payload = {"portals": [
        {"portal_color": "Blue", "entity_index": 28, "origin": [1.0, 2.0, 3.0]},
        {"portal_color": "green", "entity_index": 9, "origin": [0.0, 0.0, 0.0]},
        {"portal_color": "orange", "entity_index": 33, "origin": [4.0, 5.0, 6.0]},
        {"portal_color": "junk"},
    ]}
    controller.console.raw_text = json.dumps(payload)
    records = portal_ext.scan_portals(controller)
    assert records == [
        {"portal_color": "blue", "entity_index": 28, "origin": (1.0, 2.0, 3.0)},
        {"portal_color": "orange", "entity_index": 33, "origin": (4.0, 5.0, 6.0)},
    ]


def test_probe_helpers_validate_color(controller):
    with pytest.raises(ValueError, match="blue.*orange"):
        portal_ext.probe_portal_touch(controller, "green")
    with pytest.raises(TypeError):
        portal_ext.probe_portal_touch_at(controller, None)
    with pytest.raises(TypeError):
        portal_ext.probe_portal_traversable_at(controller, None)


def test_probe_touch_at_reports_tokenized_result(controller):
    state = {"token": None}

    def send(command):
        controller.console.commands.append(command)
        state["token"] = command.rsplit('"', 2)[1]

    controller.console.send = send
    controller.console.poll_raw_text = lambda: (
        f"__PBENCH_PORTAL_TOUCH__{state['token']}:true\n")
    assert portal_ext.probe_portal_touch_at(controller, (1, 2, 3)) is True
    assert "ProbePortalTouchAt" in controller.console.commands[-1]

    controller.console.poll_raw_text = lambda: ""
    assert portal_ext.probe_portal_touch_at(
        controller, (1, 2, 3), timeout_s=0.0) is None


# ------------------------------------------------------- vscript source guards

def test_portal_snapshot_has_single_owner_and_no_python_truth_setter():
    source = (VSCRIPTS / "device" / "portal.nut").read_text(encoding="utf-8")
    batch = (VSCRIPTS / "device" / "portal_snapshot.nut").read_text(encoding="utf-8")
    assert 'IncludeScript("pbench/device/portal_snapshot")' in source
    assert "SetPortalTruth" not in source
    assert "SyncStateToTruth" not in source
    assert "State.pair_linked" in source
    for name in ("RequestSnapshot", "CancelSnapshot", "FinishSnapshot"):
        assert name in batch



def test_fizzler_event_announces_all_portals():
    source = (VSCRIPTS / "device" / "fizzler.nut").read_text(encoding="utf-8")
    # The engine output registration keeps its stock name; the emitted
    # event's trigger_function now announces the whole-chamber effect.
    assert 'PrintOutputEvent("fizzler", "OnFizzleAllPortals", fizzler)' in source


def test_segmentation_flags_ghost_portals():
    source = (VSCRIPTS / "control" / "segmentation.nut").read_text(
        encoding="utf-8")
    assert "portal_ghost" in source
    assert "IsRealPortal" in source


def test_api_probes_declare_origin_variants_and_scan():
    source = (VSCRIPTS / "control" / "api.nut").read_text(encoding="utf-8")
    for name in ("RunPortalDetectorProbe", "ProbePortalTouchAt",
                 "ProbePortalTraversableAt", "ProbePortalTouch",
                 "PortalScanJson"):
        assert name in source
    assert "OnStartTouchPortal" in source
    assert "OnStartTouchLinkedPortal" in source


@pytest.mark.parametrize("fragments", [False, True])
def test_snapshot_client_accepts_only_current_token_and_handles_fragmented_json(controller, monkeypatch, fragments):
    from types import SimpleNamespace
    monkeypatch.setattr("pbench.control.grounded_control.portal_snapshot.uuid.uuid4",
                        lambda: SimpleNamespace(hex="current"))
    payload = {"token": "current", "revision": 3, "pair_linked": None,
               "portals": [{"portal_color": "blue", "presence": None}]}
    text = "noise\n" + SNAPSHOT_MARKER + 'old:{"token":"old","portals":[]}\n'
    text += SNAPSHOT_MARKER + "current:" + json.dumps(payload) + "\n"
    chunks = iter(list(text) if fragments else [text])
    controller.console.poll_raw_text = lambda: next(chunks, "")
    monkeypatch.setattr("pbench.control.grounded_control.portal_snapshot.time.sleep", lambda _: None)
    assert PortalSnapshotClient(controller).refresh() == payload
    assert len(controller.console.commands) == 1
    assert "RequestSnapshot" in controller.console.commands[0]
    assert not any("SetPortalTruth" in cmd for cmd in controller.console.commands)


def test_snapshot_timeout_cancels_inflight_batch(controller):
    with pytest.raises(TimeoutError):
        PortalSnapshotClient(controller).refresh(timeout_s=0)
    assert "RequestSnapshot" in controller.console.commands[0]
    assert "CancelSnapshot" in controller.console.commands[1]


def test_snapshot_invalid_payload_cancels_inflight_batch(controller, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr("pbench.control.grounded_control.portal_snapshot.uuid.uuid4",
                        lambda: SimpleNamespace(hex="current"))
    controller.console.raw_text = SNAPSHOT_MARKER + 'current:{"token":"current","portals":null}\n'
    with pytest.raises(RuntimeError, match="no portal records"):
        PortalSnapshotClient(controller).refresh()
    assert "CancelSnapshot" in controller.console.commands[-1]


def test_snapshot_cancellation_is_not_a_negative_portal_result(controller, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr("pbench.control.grounded_control.portal_snapshot.uuid.uuid4",
                        lambda: SimpleNamespace(hex="current"))
    controller.console.raw_text = SNAPSHOT_MARKER + 'current:{"token":"current","cancelled":true}\n'
    with pytest.raises(RuntimeError, match="changed during"):
        PortalSnapshotClient(controller).refresh()


@pytest.mark.parametrize("failure", [False, True])
def test_environment_pauses_after_sampling_even_when_transport_fails(failure):
    from types import SimpleNamespace
    from pbench.env.benchmark.environment import PortalBenchEnv
    events = []

    def refresh():
        events.append("sample")
        if failure:
            raise TimeoutError("detector batch")

    env = object.__new__(PortalBenchEnv)
    env.action_executor = SimpleNamespace(controller=object())
    env.runtime = SimpleNamespace(resume=lambda: events.append("resume"),
                                  setpause=lambda: events.append("pause"))
    env._portal_snapshot_client = SimpleNamespace(refresh=refresh)
    env.portal_truth_errors = []
    env.refresh_portal_truth()
    assert events == ["resume", "sample", "pause"]
    assert bool(env.portal_truth_errors) == failure
