"""Small SDK-shaped stream fixtures for model adapter tests."""
from types import SimpleNamespace


def chunk(content=None, *, finish=None, reasoning=None, usage=None):
    return SimpleNamespace(
        id="response-test", model="test-model", provider="test-provider", usage=usage,
        choices=[SimpleNamespace(index=0, finish_reason=finish,
                                 delta=SimpleNamespace(content=content, reasoning=reasoning))])


class Stream:
    def __init__(self, chunks):
        self.chunks, self.closed = chunks, False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.closed = True

    def __iter__(self):
        for item in self.chunks:
            if isinstance(item, BaseException):
                raise item
            yield item


def completion(content):
    return Stream([chunk(content), chunk(finish="stop")])
