"""Threaded Portal netconsole client."""

from __future__ import annotations

import logging
import telnetlib
import threading
import time
from typing import Any

from pbench.env.console.parser import (
    CommandOutput,
    ConsoleStreamParser,
    format_cmd_begin,
    format_cmd_end,
)


logger = logging.getLogger(__name__)


class PortalConsole:
    """Send Portal commands and expose raw text and structured event channels."""

    def __init__(self, host: str = "127.0.0.1", port: int = 3000, dbg: bool = False):
        self.dbg = dbg
        self.tn = telnetlib.Telnet(host, port, timeout=1)
        self._parser = ConsoleStreamParser()
        self._raw_text_parts: list[str] = []
        self._events: list[dict[str, Any]] = []
        self._command_output: CommandOutput | None = None
        self._cmd_seq = 0
        self._closed = False
        self._connection_error: Exception | None = None
        self._lock = threading.Lock()
        self._command_cond = threading.Condition(self._lock)
        self._reader_thread = threading.Thread(
            target=self._reader_loop,
            name=f"PortalConsoleReader:{host}:{port}",
            daemon=True,
        )
        self._reader_thread.start()
        if self.dbg:
            logger.info("Connected to console at %s:%s", host, port)
        time.sleep(0.1)
        self.poll_raw_text()

    def _reader_loop(self) -> None:
        try:
            while not self._closed:
                chunk = self.tn.read_very_eager()

                if not chunk:
                    time.sleep(0.01)
                    continue

                text = chunk.decode(errors="ignore")
                with self._command_cond:
                    self._raw_text_parts.append(text)
                    discarded = self._parser.discarded_blocks
                    parsed = self._parser.feed(text)
                    self._events.extend(parsed.events)
                    for output in parsed.command_outputs:
                        self._command_output = output
                    if self._parser.discarded_blocks != discarded:
                        logger.warning("Portal console discarded incomplete protocol block: %s",
                                       self._parser.diagnostics())
                    if self.dbg:
                        for payload in parsed.invalid_event_payloads:
                            logger.warning("PBench event parse error; raw=%r", payload)
                    if parsed.command_outputs:
                        self._command_cond.notify_all()
        except Exception as exc:
            self._fail_connection(exc)

    def _fail_connection(self, exc: Exception) -> None:
        with self._command_cond:
            if not self._closed:
                self._connection_error = exc
                self._closed = True
                logger.warning("Portal console reader/transport failed: %s", exc)
            self._command_cond.notify_all()

    def _check_connection(self) -> None:
        if self._closed:
            raise ConnectionError("Portal console connection is closed") from self._connection_error

    def command(self, cmd: str, timeout: float = 5.0) -> str:
        """Execute one marked command and return its output.

        Each invocation carries a fresh sequence number in its echoed
        markers, and only a block bearing that number satisfies the wait: a
        block belatedly printed for a command that already timed out (the
        engine processes console input FIFO but may sit on it for seconds)
        is discarded instead of being returned as this command's output.
        Raises ``TimeoutError`` when no matching block arrives within
        ``timeout`` seconds.
        """
        started = time.monotonic()
        if self.dbg:
            logger.debug("Sending command: %s", cmd)
        with self._command_cond:
            self._check_connection()
            self._cmd_seq += 1
            seq = self._cmd_seq
            self._command_output = None

        begin, end = format_cmd_begin(seq), format_cmd_end(seq)
        try:
            for line in (f"echo {begin}", cmd, f"echo {end}"):
                self.tn.write(line.strip().encode() + b"\r\n")
        except OSError as exc:
            self._fail_connection(exc)
            raise ConnectionError("Portal console write failed") from exc

        with self._command_cond:
            ready = self._command_cond.wait_for(
                lambda: (
                    self._command_output is not None
                    and self._command_output.seq == seq
                )
                or self._closed,
                timeout=max(0.0, timeout - (time.monotonic() - started)),
            )
            self._check_connection()
            block = self._command_output
            if not ready or block is None or block.seq != seq:
                diagnostics = self._parser.diagnostics()
                diagnostics.update(
                    seq=seq, elapsed_s=round(time.monotonic() - started, 3),
                    begin_seen=self._parser.last_command_started_seq == seq,
                    reader_alive=self._reader_thread.is_alive(),
                )
                logger.warning("Portal console command timeout: %s", diagnostics)
                raise TimeoutError(
                    f"Portal console command timed out after {timeout:g}s: {cmd}; "
                    f"diagnostics={diagnostics}"
                )
            output = block.text.strip()
            self._command_output = None

        if self.dbg:
            logger.debug("Command output: %s", output)
        return output

    def send(self, cmd: str) -> None:
        """Send a fire-and-forget command without response markers."""
        if self.dbg:
            logger.debug("Sending fire-and-forget command: %s", cmd)
        self._check_connection()
        try:
            self.tn.write(cmd.strip().encode() + b"\r\n")
        except OSError as exc:
            self._fail_connection(exc)
            raise ConnectionError("Portal console write failed") from exc

    def poll_raw_text(self) -> str:
        """Return and clear exact Console text received since the prior poll."""
        with self._lock:
            text = "".join(self._raw_text_parts)
            self._raw_text_parts.clear()
            return text

    def poll_events(self) -> list[dict[str, Any]]:
        """Return and clear structured PBench events parsed since the prior poll."""
        with self._lock:
            events = self._events
            self._events = []
            return events

    def close(self) -> None:
        """Close the connection and stop the reader thread."""
        with self._command_cond:
            self._closed = True
            self._command_cond.notify_all()
        self.tn.close()
        if self.dbg:
            logger.info("Closed Portal netconsole connection")
        if (
            self._reader_thread.is_alive()
            and threading.current_thread() is not self._reader_thread
        ):
            self._reader_thread.join(timeout=1.0)


__all__ = ["PortalConsole"]
