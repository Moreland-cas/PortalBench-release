from __future__ import annotations

from typing import Any


_VECTOR_KEYS = {"corner", "u_corner", "v_corner", "w_corner"}


def to_squirrel_literal(value: Any, *, key: str | None = None) -> str:
    if key in _VECTOR_KEYS:
        return _vector_literal(value)
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, str):
        return _quote(value)
    if isinstance(value, list):
        return "[" + ", ".join(to_squirrel_literal(item) for item in value) + "]"
    if isinstance(value, tuple):
        return "[" + ", ".join(to_squirrel_literal(item) for item in value) + "]"
    if isinstance(value, dict):
        parts = []
        for item_key, item_value in value.items():
            parts.append(
                f"{_table_key(item_key)} = "
                f"{to_squirrel_literal(item_value, key=str(item_key))}"
            )
        return "{ " + ", ".join(parts) + " }"
    raise TypeError(f"unsupported Squirrel literal value: {value!r}")


def _vector_literal(value: Any) -> str:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise TypeError(f"Vector value must be a 3-item list/tuple: {value!r}")
    return "Vector(" + ", ".join(_number(item) for item in value) + ")"


def _number(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"Vector component must be numeric: {value!r}")
    return repr(float(value))


def _quote(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def _table_key(value: Any) -> str:
    key = str(value)
    if key.replace("_", "").isalnum() and not key[:1].isdigit():
        return key
    return "[" + _quote(key) + "]"
