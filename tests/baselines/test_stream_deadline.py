"""Absolute response deadlines interrupt sockets, including clean-looking EOF."""
import socket
import threading
import time

import httpx
import pytest

from pbench.harnesses.common.model_stream import _ActivityStream


@pytest.mark.parametrize('finished', [False, True])
def test_deadline_interrupts_a_silent_socket_and_rejects_eof(finished):
    reader, writer = socket.socketpair()
    reader.settimeout(2)
    released = threading.Event()

    class Network:
        def get_extra_info(self, name):
            assert name == 'socket'
            return reader

    class Body(httpx.SyncByteStream):
        def __iter__(self):
            yield b'data: finish\n\n' if finished else b': heartbeat\n\n'
            # The peer remains open and silent. Only deadline shutdown wakes it.
            data = reader.recv(1024)
            if data:
                yield data

        def close(self):
            released.set()
            reader.close()

    started = time.monotonic()
    stream = _ActivityStream(Body(), httpx.Request('POST', 'https://test'),
                             {'started': started, 'transport_bytes': 0},
                             started + .1, Network())
    try:
        with pytest.raises(httpx.ReadTimeout, match='total deadline'):
            list(stream)
        assert time.monotonic() - started < 1
    finally:
        stream.close()
        writer.close()
    assert released.is_set()
    assert not stream._timer.is_alive()


def test_close_cancels_watchdog_before_releasing_reusable_connection():
    class Socket:
        def shutdown(self, how):
            pytest.fail('a closed response must never shut down its reused socket')

    class Network:
        def get_extra_info(self, name):
            return Socket()

    now = time.monotonic()
    stream = _ActivityStream(httpx.ByteStream(b'ok'), httpx.Request('POST', 'https://test'),
                             {'started': now, 'transport_bytes': 0}, now + 60, Network())
    assert list(stream) == [b'ok']
    stream.close()
    assert not stream._timer.is_alive()
