"""JSON-compatible values and line-oriented records."""
import json
from dataclasses import asdict, is_dataclass
from collections.abc import Mapping

def to_jsonable(value):
    if is_dataclass(value):
        return to_jsonable(asdict(value))
    if isinstance(value, Mapping):
        return {str(key): to_jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_jsonable(item) for item in value]
    return value


def write_jsonl(log_fp, record: dict):
    log_fp.write(json.dumps(record, ensure_ascii=False) + "\n")
