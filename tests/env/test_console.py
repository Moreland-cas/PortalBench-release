from __future__ import annotations

import threading

import pytest

from pbench.env.console import PortalConsole
from pbench.env.console.parser import CommandOutput, ConsoleStreamParser


def _client() -> PortalConsole:
    console = PortalConsole.__new__(PortalConsole)
    console.dbg = False
    console._parser = ConsoleStreamParser()
    console._raw_text_parts = []
    console._events = []
    console._command_output = None
    console._cmd_seq = 0
    console._closed = False
    console._connection_error = None
    console._lock = threading.Lock()
    console._command_cond = threading.Condition(console._lock)
    console._reader_thread = threading.Thread()
    return console


def test_console_parser_handles_markers_split_across_chunks():
    parser = ConsoleStreamParser()
    chunks = [
        "boot log\n__PBENCH_EVENT",
        '_JSON_BEGIN__{"event_type":"seen","seen_entity":"a"',
        '}__PBENCH_EVENT_JSON_END__\nnoise\n__PBENCH_CMD',
        "_BEGIN__cmd output\n",
        "__PBENCH_CMD_END__tail__PBENCH_EVENT_JSON_BEGIN__",
        '{"event_type":"agent_damage","count_delta":1}'
        "__PBENCH_EVENT_JSON_END__",
    ]
    events = []
    command_outputs = []

    for chunk in chunks:
        result = parser.feed(chunk)
        events.extend(result.events)
        command_outputs.extend(result.command_outputs)

    assert events == [
        {"event_type": "seen", "seen_entity": "a"},
        {"event_type": "agent_damage", "count_delta": 1},
    ]
    assert command_outputs == [CommandOutput("cmd output\n")]
    assert parser.pending_text == ""


def test_console_parser_extracts_event_embedded_in_command_output():
    parser = ConsoleStreamParser()
    result = parser.feed(
        "__PBENCH_CMD_BEGIN__before"
        '__PBENCH_EVENT_JSON_BEGIN__{"event_type":"progress","progress_id":"p1"}'
        "__PBENCH_EVENT_JSON_END__after__PBENCH_CMD_END__"
    )

    assert result.command_outputs == (CommandOutput("beforeafter"),)
    assert result.events == ({"event_type": "progress", "progress_id": "p1"},)


def test_console_parser_reads_sequenced_command_blocks():
    parser = ConsoleStreamParser()
    result = parser.feed("__PBENCH_CMD_BEGIN_42__out\n__PBENCH_CMD_END_42__")

    assert result.command_outputs == (CommandOutput("out\n", seq=42),)
    assert parser.pending_text == ""


def test_console_parser_retains_split_sequenced_marker():
    parser = ConsoleStreamParser()
    parser.feed("noise__PBENCH_CMD_BEGIN_4")

    result = parser.feed("2__out__PBENCH_CMD_END_42__")

    assert result.command_outputs == (CommandOutput("out", seq=42),)
    assert parser.pending_text == ""


def test_console_parser_skips_end_marker_with_wrong_sequence():
    parser = ConsoleStreamParser()
    result = parser.feed(
        "__PBENCH_CMD_BEGIN_42__a__PBENCH_CMD_END_7__b__PBENCH_CMD_END_42__"
    )

    assert result.command_outputs == (
        CommandOutput("a__PBENCH_CMD_END_7__b", seq=42),
    )


def test_console_parser_does_not_retain_unframed_console_text():
    parser = ConsoleStreamParser()

    result = parser.feed("ordinary Portal output")

    assert result.consumed_text == "ordinary Portal output"
    assert parser.pending_text == ""


def test_console_command_timeout_is_explicit():
    class FakeTelnet:
        def __init__(self):
            self.writes = []

        def write(self, data):
            self.writes.append(data)

    console = _client()
    console.tn = FakeTelnet()

    with pytest.raises(TimeoutError, match="status"):
        console.command("status", timeout=0)

    assert len(console.tn.writes) == 3


def test_console_command_marks_writes_with_fresh_sequence():
    class FakeTelnet:
        def __init__(self):
            self.writes = []

        def write(self, data):
            self.writes.append(data)

    console = _client()
    console.tn = FakeTelnet()

    with pytest.raises(TimeoutError):
        console.command("status", timeout=0)
    with pytest.raises(TimeoutError):
        console.command("status", timeout=0)

    assert console.tn.writes[0] == b"echo __PBENCH_CMD_BEGIN_1__\r\n"
    assert console.tn.writes[2] == b"echo __PBENCH_CMD_END_1__\r\n"
    assert console.tn.writes[3] == b"echo __PBENCH_CMD_BEGIN_2__\r\n"
    assert console.tn.writes[5] == b"echo __PBENCH_CMD_END_2__\r\n"


def test_console_command_ignores_stale_block_arriving_during_wait():
    class StaleTelnet:
        """Delivers a late block of an earlier timed-out command mid-send."""

        def __init__(self, console):
            self.console = console

        def write(self, data):
            line = data.decode().strip()
            if line.startswith("echo __PBENCH_CMD_BEGIN_"):
                with self.console._command_cond:
                    self.console._command_output = CommandOutput("stale", seq=1)
                    self.console._command_cond.notify_all()

    console = _client()
    console._cmd_seq = 41  # the fresh command is seq 42; the stale block is seq 1
    console.tn = StaleTelnet(console)

    with pytest.raises(TimeoutError, match="status"):
        console.command("status", timeout=0.05)


def test_console_command_returns_only_matching_sequence():
    class RespondingTelnet:
        def __init__(self, console):
            self.console = console

        def write(self, data):
            line = data.decode().strip()
            if line.startswith("echo __PBENCH_CMD_END_"):
                seq = int(line[len("echo __PBENCH_CMD_END_") : -2])
                with self.console._command_cond:
                    self.console._command_output = CommandOutput("ok\n", seq=seq)
                    self.console._command_cond.notify_all()

    console = _client()
    console.tn = RespondingTelnet(console)

    assert console.command("status", timeout=1.0) == "ok"


@pytest.mark.parametrize("seq", [None, 1, 42, 123456])
def test_parser_accepts_every_two_chunk_and_bytewise_partition(seq):
    suffix = "" if seq is None else f"_{seq}"
    frame = (f"__PBENCH_CMD_BEGIN{suffix}__before"
             '__PBENCH_EVENT_JSON_BEGIN__{"event_type":"seen"}'
             "__PBENCH_EVENT_JSON_END__after"
             f"__PBENCH_CMD_END{suffix}__")
    partitions = [[frame[:i], frame[i:]] for i in range(1, len(frame))]
    partitions.append(list(frame))
    for chunks in partitions:
        parser = ConsoleStreamParser()
        results = [parser.feed(chunk) for chunk in chunks]
        assert tuple(out for result in results for out in result.command_outputs) == (
            CommandOutput("beforeafter", seq=seq),
        ), chunks
        assert tuple(event for result in results for event in result.events) == (
            {"event_type": "seen"},
        )
        assert parser.pending_text == ""


def test_parser_recovers_after_missing_end_and_keeps_embedded_events():
    parser = ConsoleStreamParser()
    parser.feed('__PBENCH_CMD_BEGIN_1__old'
                '__PBENCH_EVENT_JSON_BEGIN__{"event_type":"seen"}'
                '__PBENCH_EVENT_JSON_END__')
    result = parser.feed('__PBENCH_CMD_BEGIN_2__new__PBENCH_CMD_END_2__')
    assert result.command_outputs == (CommandOutput("new", seq=2),)
    assert result.events == ({"event_type": "seen"},)
    assert parser.discarded_blocks == 1
    assert parser.pending_text == ""


def test_parser_recovers_after_truncated_event():
    parser = ConsoleStreamParser()
    parser.feed('__PBENCH_EVENT_JSON_BEGIN__{"broken":')
    result = parser.feed('__PBENCH_CMD_BEGIN_2__ok__PBENCH_CMD_END_2__')
    assert result.command_outputs == (CommandOutput("ok", seq=2),)
    assert parser.discarded_blocks == 1


def test_parser_bounds_unterminated_payload():
    parser = ConsoleStreamParser(max_pending_chars=64)
    parser.feed('__PBENCH_CMD_BEGIN_1__' + 'x' * 100)
    assert len(parser.pending_text) <= 64
    assert parser.discarded_blocks == 1
    result = parser.feed('__PBENCH_CMD_BEGIN_2__ok__PBENCH_CMD_END_2__')
    assert result.command_outputs == (CommandOutput("ok", seq=2),)


@pytest.mark.parametrize("error", [EOFError("closed"), OSError("lost socket")])
def test_reader_disconnect_wakes_pending_command_and_rejects_later_writes(error):
    console = _client()
    disconnect = threading.Event()

    class DisconnectingTelnet:
        writes = []

        def read_very_eager(self):
            assert disconnect.wait(2)
            raise error

        def write(self, data):
            self.writes.append(data)
            if b"CMD_END" in data:
                disconnect.set()

    console.tn = DisconnectingTelnet()
    console._reader_thread = threading.Thread(target=console._reader_loop, daemon=True)
    console._reader_thread.start()
    try:
        with pytest.raises(ConnectionError, match="closed") as failure:
            console.command("status", timeout=2)
        assert failure.value.__cause__ is error
        count = len(console.tn.writes)
        with pytest.raises(ConnectionError):
            console.command("status")
        with pytest.raises(ConnectionError):
            console.send("status")
        assert len(console.tn.writes) == count
    finally:
        disconnect.set()
        console._reader_thread.join(timeout=2)


def test_timeout_reports_protocol_state_without_payload():
    console = _client()
    console.tn = type("SilentTelnet", (), {"write": lambda self, data: None})()
    console._parser.feed('__PBENCH_CMD_BEGIN_1__private payload')
    with pytest.raises(TimeoutError) as failure:
        console.command("status", timeout=0)
    message = str(failure.value)
    assert "'begin_seen': True" in message
    assert "'pending_seq': 1" in message
    assert "reader_alive" in message
    assert "private payload" not in message
