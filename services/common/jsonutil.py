"""JSON encoding and decoding on top of the standard library.

Replaces `orjson`, which has unfixed memory-safety and key-confusion advisories (see the
Dependabot alerts of December 2026). The behaviour the services relied on is kept:

- `dumps` returns compact UTF-8 **bytes**, leaves non-ASCII text unescaped, writes NaN and
  infinity as `null`, and encodes datetimes, dates, times, UUIDs, enums and dataclasses.
- Anything it cannot encode raises `TypeError`.
- `loads` takes str or bytes and raises `JSONDecodeError` for anything that is not strict JSON,
  including `NaN` and `Infinity`.
"""

import dataclasses
import datetime
import enum
import json
import math
import uuid
from json import JSONDecodeError

__all__ = ["JSONDecodeError", "dumps", "loads"]


def _encode_extra(obj, default):
    if isinstance(obj, (datetime.date, datetime.time)):
        return obj.isoformat()
    if isinstance(obj, uuid.UUID):
        return str(obj)
    if isinstance(obj, enum.Enum):
        return obj.value
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return dataclasses.asdict(obj)
    if default is not None:
        return default(obj)
    raise TypeError(f"Type is not JSON serializable: {type(obj).__name__}")


def _null_non_finite(obj):
    """Copy of `obj` with NaN and infinity replaced by None."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {key: _null_non_finite(value) for key, value in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_null_non_finite(value) for value in obj]
    return obj


def dumps(obj, *, default=None, sort_keys=False, indent=None) -> bytes:
    """Serialize `obj` to UTF-8 encoded JSON."""

    def encode(value):
        return json.dumps(
            value,
            # What the extra encoders return can hold a NaN too.
            default=lambda extra: _null_non_finite(_encode_extra(extra, default)),
            sort_keys=sort_keys,
            indent=indent,
            separators=(",", ": " if indent else ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")

    try:
        try:
            return encode(obj)
        except ValueError:
            # Either a non-finite float, which is written as null, or a real failure that
            # raises again here.
            return encode(_null_non_finite(obj))
    except (ValueError, RecursionError) as e:
        raise TypeError(f"Value is not JSON serializable: {e}") from e


def _reject_constant(name):
    raise JSONDecodeError(f"{name} is not valid JSON", name, 0)


def loads(data):
    """Deserialize a str, bytes, bytearray or memoryview holding strict JSON."""
    if isinstance(data, (bytes, bytearray, memoryview)):
        try:
            data = str(data, "utf-8")
        except (UnicodeDecodeError, ValueError) as e:
            raise JSONDecodeError(f"Input is not valid UTF-8: {e}", "", 0) from e
    elif not isinstance(data, str):
        raise JSONDecodeError(f"Input must be str or bytes, not {type(data).__name__}", "", 0)
    try:
        return json.loads(data, parse_constant=_reject_constant)
    except RecursionError as e:
        raise JSONDecodeError("Input is nested too deeply", "", 0) from e
