"""Transport for the VScript-owned portal snapshot.

Python requests one batch and waits for its token. It does not classify portals,
retain portal truth, or publish state back into the game. Detector semantics
and the relationship to rendering still require the live regression procedure.
"""

from __future__ import annotations

import json
import math
import time
import uuid

SNAPSHOT_MARKER = "__PBENCH_PORTAL_SNAPSHOT__"


class PortalSnapshotClient:
    def __init__(self, controller):
        self.console = controller.console

    def refresh(self, *, timeout_s: float = 0.5) -> dict:
        """Request a concurrent sample while the game is simulating.

        A failed sample is cancelled, so late detector callbacks cannot turn
        an unknown result into a confirmed observation after the caller pauses.
        """
        if not math.isfinite(timeout_s) or timeout_s < 0:
            raise ValueError("timeout_s must be finite and non-negative")
        token = uuid.uuid4().hex
        prefix = f"{SNAPSHOT_MARKER}{token}:"
        self.console.send(
            f"script PBench.Portal.RequestSnapshot({json.dumps(token)})")
        deadline = time.monotonic() + timeout_s
        received = ""
        try:
            while time.monotonic() < deadline:
                received += self.console.poll_raw_text()
                for line in received.splitlines(keepends=True):
                    start = line.find(prefix)
                    if start < 0 or not line.endswith(("\n", "\r")):
                        continue
                    payload = json.loads(line[start + len(prefix):])
                    if not isinstance(payload, dict) or payload.get("token") != token:
                        raise RuntimeError("invalid portal snapshot response")
                    if payload.get("cancelled"):
                        raise RuntimeError("portal changed during snapshot sampling")
                    if not isinstance(payload.get("portals"), list):
                        raise RuntimeError("portal snapshot has no portal records")
                    return payload
                # Keep a partial final line, including a fragmented token/JSON.
                if "\n" in received:
                    received = received.rsplit("\n", 1)[1]
                if len(received) > 65536:
                    raise RuntimeError("portal snapshot response exceeded size limit")
                time.sleep(0.01)
            raise TimeoutError("portal snapshot detector batch timed out")
        except BaseException:
            self.console.command(
                f"script PBench.Portal.CancelSnapshot({json.dumps(token)})",
                timeout=1.0,
            )
            raise
