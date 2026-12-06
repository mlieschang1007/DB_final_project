"""Compare two primary-key-ordered source/reconstruction row streams.

Callers must use the same column and primary-key order and the approved
per-column encoding before comparison. Strings are compared as returned.
This module is for exact base-relation reconstruction, with no float
tolerance or SQL query ORDER BY assumptions.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from hashlib import sha256
from itertools import zip_longest
from typing import Iterable, Sequence, Tuple


@dataclass(frozen=True)
class RelationEvidence:
    rows: int
    sha256: str


def canonical_value(value):
    if value is None:
        return b"N", b""
    if type(value) is int:
        return b"I", str(value).encode("ascii")
    if type(value) is date:
        return b"D", value.isoformat().encode("ascii")
    if type(value) is str:
        return b"S", value.encode("utf-8")
    if type(value) is bytes:
        return b"B", value
    if type(value) is Decimal and value.is_finite():
        if not value:
            return b"F", b"0"
        normalized = format(value, "f")
        if "." in normalized:
            normalized = normalized.rstrip("0").rstrip(".")
        return b"F", normalized.encode("ascii")
    raise TypeError(f"Unsupported exact relation value type: {type(value).__name__}")


def compare_relation(
    source: Iterable[Sequence],
    reconstructed: Iterable[Sequence],
    columns: Sequence[str],
    key_columns: Tuple[int, ...],
) -> RelationEvidence:
    if (not columns or len(set(columns)) != len(columns) or not key_columns
            or len(set(key_columns)) != len(key_columns)
            or any(index < 0 or index >= len(columns) for index in key_columns)):
        raise ValueError("Provide distinct column names and valid primary-key column indexes")

    digest = sha256()
    digest.update(b"TPC-H exact relation\x00" + len(columns).to_bytes(8, "big"))
    for column in columns:
        name = column.encode("utf-8")
        digest.update(len(name).to_bytes(8, "big") + name)
    digest.update(b"\x00ROWS")
    end = object()
    previous_key = None
    count = 0
    for number, (left, right) in enumerate(zip_longest(source, reconstructed, fillvalue=end), 1):
        if left is end:
            raise ValueError(f"Unexpected reconstructed row at position {number}")
        if right is end:
            raise ValueError(f"Missing reconstructed row at position {number}")
        if len(left) != len(columns) or len(right) != len(columns):
            raise ValueError(f"Column count mismatch at row {number}")
        key = tuple(left[index] for index in key_columns)
        if any(type(value) is not int for value in key):
            raise ValueError(f"Expected integer TPC-H primary-key members at row {number}")
        if previous_key is not None and key <= previous_key:
            raise ValueError(f"Source primary key is repeated or out of order at row {number}")

        digest.update(b"R")
        for column, original, rebuilt in zip(columns, left, right):
            encoded = canonical_value(original)
            if encoded != canonical_value(rebuilt):
                raise ValueError(f"Reconstruction mismatch at row {number}, column {column}")
            tag, payload = encoded
            digest.update(tag + len(payload).to_bytes(8, "big") + payload)
        previous_key = key
        count += 1
    return RelationEvidence(count, digest.hexdigest())
