import dataclasses
import datetime
import decimal
import enum
import uuid

import pytest

from common import jsonutil


class Color(enum.Enum):
    RED = "red"


@dataclasses.dataclass
class Point:
    x: float
    y: float


def test_dumps_is_compact_utf8_bytes():
    assert jsonutil.dumps({"a": [1, 2], "b": "°C"}) == '{"a":[1,2],"b":"°C"}'.encode()


def test_dumps_sort_keys_and_indent():
    assert jsonutil.dumps({"b": 1, "a": 2}, sort_keys=True) == b'{"a":2,"b":1}'
    assert jsonutil.dumps({"a": [1]}, indent=2) == b'{\n  "a": [\n    1\n  ]\n}'


def test_dumps_extra_types():
    stamp = datetime.datetime(2026, 1, 2, 3, 4, 5, tzinfo=datetime.timezone.utc)
    value = [stamp, stamp.date(), uuid.UUID(int=1), Color.RED, Point(1.0, float("nan"))]
    assert jsonutil.loads(jsonutil.dumps(value)) == [
        "2026-01-02T03:04:05+00:00",
        "2026-01-02",
        "00000000-0000-0000-0000-000000000001",
        "red",
        {"x": 1.0, "y": None},
    ]


def test_dumps_writes_non_finite_floats_as_null():
    value = {"a": float("nan"), "b": [float("inf"), float("-inf")]}
    assert jsonutil.dumps(value) == b'{"a":null,"b":[null,null]}'
    nan_from_default = jsonutil.dumps(decimal.Decimal("NaN"), default=float)
    assert nan_from_default == b"null"


def test_dumps_raises_type_error_for_what_it_cannot_encode():
    circular = []
    circular.append(circular)
    for value in (object(), decimal.Decimal("1.5"), circular, "\ud800"):
        with pytest.raises(TypeError):
            jsonutil.dumps(value)


def test_loads_accepts_str_and_bytes():
    for data in ('{"a":1}', b'{"a":1}', bytearray(b'{"a":1}'), memoryview(b'{"a":1}')):
        assert jsonutil.loads(data) == {"a": 1}


@pytest.mark.parametrize("data", ["", "{", "NaN", "[Infinity]", b"\xff\xfe", None, "[" * 100000])
def test_loads_rejects_what_is_not_strict_json(data):
    with pytest.raises(jsonutil.JSONDecodeError):
        jsonutil.loads(data)
