"""Receive one complete generation; transport activity is not model progress."""
from __future__ import annotations

import time
import socket
import threading
from contextlib import contextmanager
from contextvars import ContextVar

import httpx

REFUSAL_FINISH_REASONS = {'content_filter', 'safety', 'blocklist', 'prohibited_content', 'image_safety'}
_generation_deadline = ContextVar('pbench_generation_deadline', default=None)


@contextmanager
def generation_deadline(deadline):
    """Carry one decision's deadline through all requests without changing clients."""
    token = _generation_deadline.set(deadline)
    try:
        yield
    finally:
        _generation_deadline.reset(token)


class IncompleteModelStreamError(RuntimeError):
    """The connection ended without a generation finish marker."""


class ModelStreamAPIError(RuntimeError):
    def __init__(self, code, error=None):
        self.status_code = int(code) if str(code).isdigit() else None
        self.body = {'error': error} if isinstance(error, dict) else {'error': {'code': code}}
        message = error.get('message') if isinstance(error, dict) else None
        super().__init__(f"Model stream returned an error (code={code})" + (f': {message}' if message else ''))


class _ActivityStream(httpx.SyncByteStream):
    def __init__(self, inner, request, state, deadline, network_stream=None):
        self.inner, self.request = inner, request
        self.state, self.deadline = state, deadline
        self._expired = threading.Event()
        self._timer = None
        # Closing a response from another thread does not reliably interrupt a
        # blocking recv on Windows/Linux. Shutdown wakes that read immediately.
        sock = network_stream.get_extra_info('socket') if network_stream is not None else None
        if sock is not None:
            def expire():
                self._expired.set()
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                finally:
                    sock.close()
            self._timer = threading.Timer(max(0.0, deadline - time.monotonic()), expire)
            self._timer.daemon = True
            self._timer.start()

    def __iter__(self):
        try:
            for data in self.inner:
                from pbench.live_status import transport_activity
                transport_activity()
                now = time.monotonic()
                self.state["transport_bytes"] += len(data)
                self.state["last_transport_seconds"] = now - self.state["started"]
                self._check_deadline(now)
                yield data
            # Shutdown can look like clean EOF, even after a finish marker.
            self._check_deadline(time.monotonic())
        except Exception as exc:
            if self._expired.is_set():
                raise httpx.ReadTimeout("Model request total deadline exceeded", request=self.request) from exc
            raise

    def _check_deadline(self, now):
        if self._expired.is_set() or now >= self.deadline:
            raise httpx.ReadTimeout("Model request total deadline exceeded", request=self.request)

    def close(self):
        if self._timer is not None:
            self._timer.cancel()
            self._timer.join()
        self.inner.close()


def transport_hooks(total_timeout_s):
    """Track SSE comments too; enforce total time even on heartbeat-only streams.

    A response watchdog interrupts blocked network reads at the absolute
    deadline. Cancel/join it before releasing the connection back to the pool.
    """
    def start(request):
        request.extensions["pbench_started"] = time.monotonic()
        deadline = _generation_deadline.get()
        if deadline is not None:
            if request.extensions['pbench_started'] >= deadline:
                raise httpx.ReadTimeout("Model request total deadline exceeded", request=request)
            request.extensions['pbench_deadline'] = deadline
            remaining = max(0.001, deadline - request.extensions['pbench_started'])
            request.extensions['timeout'] = {
                key: remaining if value is None else min(value, remaining)
                for key, value in request.extensions.get('timeout', {}).items()}

    def response(response):
        started = response.request.extensions["pbench_started"]
        state = {"started": started, "transport_bytes": 0, "last_transport_seconds": None}
        response.extensions["pbench_activity"] = state
        deadline = min(started + total_timeout_s,
                       response.request.extensions.get('pbench_deadline', float('inf')))
        response.stream = _ActivityStream(response.stream, response.request, state, deadline,
                                          response.extensions.get('network_stream'))

    return {"request": [start], "response": [response]}


def receive_generation(client, request, progress):
    """Normalize OpenAI-compatible chunks; require finish plus clean stream end."""
    parts, finish_reason, usage = [], None, None
    metadata = {"model": None, "provider": None, "response_id": None}
    started = time.monotonic()
    with client.chat.completions.create(**request) as stream:
        try:
            for chunk in stream:
                elapsed = time.monotonic() - started
                progress["chunks"] = progress.get("chunks", 0) + 1
                progress.setdefault("first_chunk_seconds", elapsed)
                progress["last_chunk_seconds"] = elapsed
                error = getattr(chunk, "error", None)
                if error:
                    code = error.get("code") if isinstance(error, dict) else getattr(error, "code", None)
                    raise ModelStreamAPIError(code, error if isinstance(error, dict) else None)
                for field, attr in (("model", "model"), ("provider", "provider"), ("response_id", "id")):
                    metadata[field] = getattr(chunk, attr, None) or metadata[field]
                if getattr(chunk, "usage", None) is not None:
                    usage = chunk.usage.model_dump()
                for choice in chunk.choices or ():
                    if choice.index != 0:
                        raise ModelStreamAPIError("unexpected_choice_index")
                    delta = choice.delta
                    content = getattr(delta, "content", None)
                    if content:
                        if not isinstance(content, str):
                            raise ModelStreamAPIError("invalid_content")
                        parts.append(content)
                        progress["content_chars"] = progress.get("content_chars", 0) + len(content)
                    if any(getattr(delta, key, None) for key in ("reasoning", "reasoning_content", "reasoning_details")):
                        progress["reasoning_chunks"] = progress.get("reasoning_chunks", 0) + 1
                    if getattr(delta, 'refusal', None):
                        raise ModelStreamAPIError('content_filter', {'code': 'content_filter',
                                                  'message': str(delta.refusal)})
                    if choice.finish_reason is not None:
                        finish_reason = choice.finish_reason
                        if str(finish_reason).lower() in REFUSAL_FINISH_REASONS:
                            raise ModelStreamAPIError(finish_reason, {'code': finish_reason})
                        if choice.finish_reason == "error":
                            raise ModelStreamAPIError("generation_error")
        except Exception:
            # An incomplete generation is diagnostic evidence, never an action.
            progress.update(metadata, finish_reason=finish_reason, usage=usage,
                            partial_text=''.join(parts)[:8192],
                            partial_text_truncated=sum(map(len, parts)) > 8192)
            raise
        finally:
            # SDK filters SSE comments, while the transport hook sees their bytes.
            activity = getattr(getattr(stream, "response", None), "extensions", {}).get("pbench_activity", {})
            progress.update({key: value for key, value in activity.items() if key != "started"})
    if finish_reason is None:
        progress.update(metadata, finish_reason=None, usage=usage,
                        partial_text=''.join(parts)[:8192],
                        partial_text_truncated=sum(map(len, parts)) > 8192)
        raise IncompleteModelStreamError("Stream ended before a generation finish marker")
    return "".join(parts), {**metadata, "finish_reason": finish_reason, "usage": usage}
