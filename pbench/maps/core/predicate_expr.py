from __future__ import annotations

from dataclasses import dataclass
from typing import Any


class PredicateSyntaxError(ValueError):
    pass


@dataclass(frozen=True)
class _Token:
    kind: str
    value: str
    pos: int


_SYMBOLS = {
    "(": "LPAREN",
    ")": "RPAREN",
    ",": "COMMA",
    "&": "AND",
    "|": "OR",
    "!": "NOT",
}


def parse_predicate_expr(text: str) -> list[Any]:
    parser = _Parser(_tokenize(text))
    expr = parser.parse_or()
    parser.expect("EOF")
    return expr


def _tokenize(text: str) -> list[_Token]:
    tokens: list[_Token] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if ch in _SYMBOLS:
            tokens.append(_Token(_SYMBOLS[ch], ch, i))
            i += 1
            continue
        if ch in {'"', "'"}:
            quote = ch
            start = i
            i += 1
            value_chars: list[str] = []
            while i < len(text) and text[i] != quote:
                if text[i] == "\\" and i + 1 < len(text):
                    i += 1
                value_chars.append(text[i])
                i += 1
            if i >= len(text):
                raise PredicateSyntaxError(f"unterminated string at {start}")
            i += 1
            tokens.append(_Token("IDENT", "".join(value_chars), start))
            continue

        start = i
        while i < len(text) and not text[i].isspace() and text[i] not in _SYMBOLS:
            i += 1
        tokens.append(_Token("IDENT", text[start:i], start))

    tokens.append(_Token("EOF", "", len(text)))
    return tokens


class _Parser:
    def __init__(self, tokens: list[_Token]):
        self.tokens = tokens
        self.index = 0

    @property
    def current(self) -> _Token:
        return self.tokens[self.index]

    def advance(self) -> _Token:
        token = self.current
        self.index += 1
        return token

    def accept(self, kind: str) -> _Token | None:
        if self.current.kind != kind:
            return None
        return self.advance()

    def expect(self, kind: str) -> _Token:
        token = self.accept(kind)
        if token is None:
            raise PredicateSyntaxError(
                f"expected {kind}, got {self.current.kind} at {self.current.pos}"
            )
        return token

    def parse_or(self) -> list[Any]:
        left = self.parse_and()
        items = [left]
        while self.accept("OR") is not None:
            items.append(self.parse_and())
        if len(items) == 1:
            return left
        return ["or", *items]

    def parse_and(self) -> list[Any]:
        left = self.parse_temporal()
        items = [left]
        while self.accept("AND") is not None:
            items.append(self.parse_temporal())
        if len(items) == 1:
            return left
        return ["and", *items]

    def parse_temporal(self) -> list[Any]:
        left = self.parse_not()
        if self.accept_ident("handoff") is not None:
            right = self.parse_not()
            self.expect("COMMA")
            max_gap = self.expect("IDENT").value
            return ["handoff", max_gap, left, right]
        if self.accept_ident("for") is not None:
            seconds = self.expect("IDENT").value
            return ["for", seconds, left]
        if self.accept_ident("recent") is not None:
            seconds = self.expect("IDENT").value
            return ["recent", seconds, left]
        return left

    def parse_not(self) -> list[Any]:
        if self.accept("NOT") is not None:
            return ["not", self.parse_not()]
        if self.accept_ident("once") is not None:
            return ["once", self.parse_not()]
        return self.parse_primary()

    def accept_ident(self, value: str) -> _Token | None:
        if self.current.kind == "IDENT" and self.current.value == value:
            return self.advance()
        return None

    def peek(self, offset: int = 1) -> _Token:
        index = self.index + offset
        if index >= len(self.tokens):
            return self.tokens[-1]
        return self.tokens[index]

    def parse_primary(self) -> list[Any]:
        self.expect("LPAREN")
        if self.current.kind != "IDENT" or self.peek().kind != "COMMA":
            expr = self.parse_or()
            self.expect("RPAREN")
            return expr

        first = self.expect("IDENT").value
        if self.current.kind != "COMMA":
            raise PredicateSyntaxError(
                "predicate calls must look like "
                f"(target, Method, ...), got {first!r} at {self.current.pos}"
            )

        self.expect("COMMA")
        method = self.expect("IDENT").value
        parts: list[str] = [first, method]
        while self.accept("COMMA") is not None:
            parts.append(self.expect("IDENT").value)
        self.expect("RPAREN")
        return parts
