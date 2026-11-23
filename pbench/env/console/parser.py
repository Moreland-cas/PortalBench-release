"""Pure streaming parser for PortalBench console protocol blocks."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any


PBENCH_EVENT_BEGIN = "__PBENCH_EVENT_JSON_BEGIN__"
PBENCH_EVENT_END = "__PBENCH_EVENT_JSON_END__"
PBENCH_CMD_BEGIN = "__PBENCH_CMD_BEGIN__"
PBENCH_CMD_END = "__PBENCH_CMD_END__"

# Command markers may carry a decimal sequence suffix
# (``__PBENCH_CMD_BEGIN_42__``); the suffix-free legacy forms keep parsing
# with ``seq=None``. The client sequences its ``echo`` markers so a block
# belatedly printed for a command that already timed out can never be
# mistaken for the response of a later command.
_CMD_BEGIN_RE = re.compile(r"__PBENCH_CMD_BEGIN(?:_(\d+))?__")
_CMD_END_RE = re.compile(r"__PBENCH_CMD_END(?:_(\d+))?__")
# Retain digits and the first trailing underscore until the marker is complete.
_PARTIAL_SEQ_BEGIN_RE = re.compile(r"__PBENCH_CMD_BEGIN_\d*_?$")


def format_cmd_begin(seq: int) -> str:
    """Sequenced BEGIN marker text for one client-issued command."""
    return f"__PBENCH_CMD_BEGIN_{seq}__"


def format_cmd_end(seq: int) -> str:
    """Sequenced END marker text for one client-issued command."""
    return f"__PBENCH_CMD_END_{seq}__"


@dataclass(frozen=True, slots=True)
class CommandOutput:
    """One completed command block: its payload and marker sequence."""

    text: str
    seq: int | None = None


@dataclass(frozen=True, slots=True)
class ConsoleParseResult:
    """Complete protocol records parsed from one newly supplied text chunk."""

    consumed_text: str
    events: tuple[dict[str, Any], ...]
    command_outputs: tuple[CommandOutput, ...]
    invalid_event_payloads: tuple[str, ...]


class ConsoleStreamParser:
    """Incrementally parse command and event blocks across arbitrary chunks."""

    def __init__(self, *, max_pending_chars: int = 4 * 1024 * 1024) -> None:
        if max_pending_chars <= 0:
            raise ValueError("max_pending_chars must be positive")
        self._buffer = ""
        self._max_pending_chars = max_pending_chars
        self.last_command_started_seq: int | None = None
        self.discarded_blocks = 0

    @property
    def pending_text(self) -> str:
        """Text retained because it does not yet contain a complete block."""
        return self._buffer

    def diagnostics(self) -> dict[str, Any]:
        """Protocol state only; never expose payloads in timeout feedback."""
        marker = self._next_begin()
        return {
            "pending_chars": len(self._buffer),
            "pending_kind": marker[1] if marker else None,
            "pending_seq": marker[2] if marker else None,
            "discarded_blocks": self.discarded_blocks,
        }

    def feed(self, text: str) -> ConsoleParseResult:
        self._buffer += text
        consumed_parts: list[str] = []
        events: list[dict[str, Any]] = []
        command_outputs: list[CommandOutput] = []
        invalid_payloads: list[str] = []

        while True:
            marker = self._next_begin()
            if marker is None:
                consumed_parts.append(self._consume_plain_text())
                break

            begin_index, kind, seq, payload_start = marker
            if kind == "command":
                self.last_command_started_seq = seq
            if kind == "event":
                payload_end = self._buffer.find(PBENCH_EVENT_END, payload_start)
                block_end = payload_end + len(PBENCH_EVENT_END) if payload_end >= 0 else -1
            else:
                cmd_end = self._find_cmd_end(payload_start, seq)
                payload_end, block_end = (cmd_end[0], cmd_end[1]) if cmd_end else (-1, -1)

            # Commands are issued serially: a newer BEGIN cannot be nested in
            # the old reply. Recover after an interrupted command/map change.
            next_command = _CMD_BEGIN_RE.search(self._buffer, payload_start)
            next_begin = next_command.start() if next_command else -1
            if kind == "event":
                next_event = self._buffer.find(PBENCH_EVENT_BEGIN, payload_start)
                if next_event >= 0 and (next_begin < 0 or next_event < next_begin):
                    next_begin = next_event
            if next_begin >= 0 and (payload_end < 0 or next_begin < payload_end):
                if kind == "command":
                    _, recovered_events, recovered_invalid = self._parse_command_payload(
                        self._buffer[payload_start:next_begin]
                    )
                    events.extend(recovered_events)
                    invalid_payloads.extend(recovered_invalid)
                consumed_parts.append(self._buffer[:next_begin])
                self._buffer = self._buffer[next_begin:]
                self.discarded_blocks += 1
                continue

            if payload_end < 0:
                if len(self._buffer) - begin_index > self._max_pending_chars:
                    self.discarded_blocks += 1
                    consumed_parts.append(self._consume_plain_text())
                    break
                if begin_index:
                    consumed_parts.append(self._buffer[:begin_index])
                    self._buffer = self._buffer[begin_index:]
                break

            payload = self._buffer[payload_start:payload_end]
            if kind == "event":
                self._decode_event(payload, events, invalid_payloads)
            else:
                output, embedded_events, embedded_invalid = self._parse_command_payload(
                    payload
                )
                command_outputs.append(CommandOutput(text=output, seq=seq))
                events.extend(embedded_events)
                invalid_payloads.extend(embedded_invalid)

            consumed_parts.append(self._buffer[:block_end])
            self._buffer = self._buffer[block_end:]

        return ConsoleParseResult(
            consumed_text="".join(consumed_parts),
            events=tuple(events),
            command_outputs=tuple(command_outputs),
            invalid_event_payloads=tuple(invalid_payloads),
        )

    def _consume_plain_text(self) -> str:
        """Consume text while retaining a possible split begin marker suffix."""
        keep = 0
        for marker in (PBENCH_EVENT_BEGIN, PBENCH_CMD_BEGIN):
            for length in range(1, min(len(marker), len(self._buffer) + 1)):
                if self._buffer.endswith(marker[:length]):
                    keep = max(keep, length)
        partial_seq = _PARTIAL_SEQ_BEGIN_RE.search(self._buffer)
        if partial_seq:
            keep = max(keep, partial_seq.end() - partial_seq.start())
        consumed_until = len(self._buffer) - keep
        consumed = self._buffer[:consumed_until]
        self._buffer = self._buffer[consumed_until:]
        return consumed

    def _next_begin(self) -> tuple[int, str, int | None, int] | None:
        """Earliest block opener as ``(index, kind, seq, payload_start)``."""
        found: tuple[int, str, int | None, int] | None = None
        index = self._buffer.find(PBENCH_EVENT_BEGIN)
        if index >= 0:
            found = (index, "event", None, index + len(PBENCH_EVENT_BEGIN))
        cmd_match = _CMD_BEGIN_RE.search(self._buffer)
        if cmd_match is not None and (found is None or cmd_match.start() < found[0]):
            seq = int(cmd_match.group(1)) if cmd_match.group(1) is not None else None
            found = (cmd_match.start(), "command", seq, cmd_match.end())
        return found

    def _find_cmd_end(self, payload_start: int, seq: int | None) -> tuple[int, int] | None:
        """``(payload_end, block_end)`` of the END marker matching ``seq``.

        END markers carrying a different sequence are skipped rather than
        treated as payload delimiters, so interleaved late blocks cannot
        truncate each other.
        """
        for match in _CMD_END_RE.finditer(self._buffer, payload_start):
            end_seq = int(match.group(1)) if match.group(1) is not None else None
            if end_seq == seq:
                return match.start(), match.end()
        return None

    @staticmethod
    def _decode_event(
        payload: str,
        events: list[dict[str, Any]],
        invalid_payloads: list[str],
    ) -> None:
        try:
            event = json.loads(payload)
        except json.JSONDecodeError:
            invalid_payloads.append(payload)
            return
        if not isinstance(event, dict):
            invalid_payloads.append(payload)
            return
        events.append(event)

    @classmethod
    def _parse_command_payload(
        cls,
        text: str,
    ) -> tuple[str, list[dict[str, Any]], list[str]]:
        output_parts: list[str] = []
        events: list[dict[str, Any]] = []
        invalid_payloads: list[str] = []
        cursor = 0

        while True:
            begin_index = text.find(PBENCH_EVENT_BEGIN, cursor)
            if begin_index < 0:
                output_parts.append(text[cursor:])
                break

            payload_start = begin_index + len(PBENCH_EVENT_BEGIN)
            end_index = text.find(PBENCH_EVENT_END, payload_start)
            if end_index < 0:
                output_parts.append(text[cursor:])
                break

            output_parts.append(text[cursor:begin_index])
            cls._decode_event(
                text[payload_start:end_index],
                events,
                invalid_payloads,
            )
            cursor = end_index + len(PBENCH_EVENT_END)

        return "".join(output_parts), events, invalid_payloads


__all__ = [
    "CommandOutput",
    "ConsoleParseResult",
    "ConsoleStreamParser",
    "PBENCH_CMD_BEGIN",
    "PBENCH_CMD_END",
    "PBENCH_EVENT_BEGIN",
    "PBENCH_EVENT_END",
    "format_cmd_begin",
    "format_cmd_end",
]
