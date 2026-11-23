"""Optional Linux client for the Portal speed-control preload library."""

import os
import socket
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass
class ClockStatus:
    speed: float
    virtual_ns: int


class SpeedHackClient:
    def __init__(self, sock_path, process_id, 
                 startup_timeout=15.0):
        self.socket_path = Path(sock_path).expanduser().resolve()
        self.process_id = process_id
        if startup_timeout > 0:
            self.wait_until_ready(timeout=startup_timeout)

    def wait_until_ready(self, timeout=15.0):
        deadline = time.monotonic() + timeout

        while time.monotonic() < deadline:
            if self.process_id is not None and not _pid_exists(self.process_id):
                raise RuntimeError(
                    f"Target process exited before the control socket came up. "
                    f"pid={self.process_id}"
                )

            try:
                self.status()
                return
            except OSError:
                time.sleep(0.1)

        raise TimeoutError(f"Timed out waiting for control socket: {self.socket_path}")

    def set_speed(self, value):
        if value < 0:
            raise ValueError("Speed must be non-negative")
        self._send_command(f"speed {value}")

    def pause(self):
        self._send_command("pause")

    def resume(self):
        self._send_command("resume")

    def unpause(self):
        self.resume()

    def status(self) -> ClockStatus:
        reply = self._send_command("status")
        parts = reply.split()
        if len(parts) != 3 or parts[0] != "ok":
            raise RuntimeError(f"Unexpected status reply: {reply!r}")

        speed = float(parts[1].split("=", 1)[1])
        virtual_ns = int(parts[2].split("=", 1)[1])
        return ClockStatus(speed=speed, virtual_ns=virtual_ns)

    def close(self):
        return None

    def _send_command(self, command: str) -> str:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.connect(str(self.socket_path))
            client.sendall(f"{command}\n".encode("ascii"))
            client.shutdown(socket.SHUT_WR)

            chunks: list[bytes] = []
            while True:
                chunk = client.recv(4096)
                if not chunk:
                    break
                chunks.append(chunk)

        reply = b"".join(chunks).decode("ascii", errors="strict").strip()
        if not reply.startswith("ok"):
            raise RuntimeError(reply or "empty reply from xspeedhack preload library")
        return reply

    def __enter__(self) -> "SpeedHackClient":
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()


def _pid_exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True
