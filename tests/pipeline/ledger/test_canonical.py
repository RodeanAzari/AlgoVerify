"""Canonical JSON: fixed vectors written by hand, rejection of unsafe types, invariants."""

import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from pipeline.ledger.canonical import (
    CanonicalJSONError,
    JSONValue,
    canonical_json,
    payload_hash,
)

VECTORS: list[tuple[JSONValue, bytes]] = [
    ({}, b"{}"),
    ([], b"[]"),
    (None, b"null"),
    (True, b"true"),
    (0, b"0"),
    (-12345678901234567890, b"-12345678901234567890"),
    ("", b'""'),
    ({"b": 1, "a": [True, None, "x"]}, b'{"a":[true,null,"x"],"b":1}'),
    ({"z": {"y": 1, "x": 2}, "a": {}}, b'{"a":{},"z":{"x":2,"y":1}}'),
    # Code point order: "B" (66) < "_" (95) < "a" (97).
    ({"a": 1, "B": 2, "_": 3}, b'{"B":2,"_":3,"a":1}'),
    # Non-ASCII is raw UTF-8, not \u escapes.
    ({"é": "日本"}, '{"é":"日本"}'.encode()),
    # Control characters and quotes are escaped.
    ({"k": 'line\n"q"\\'}, b'{"k":"line\\n\\"q\\"\\\\"}'),
]


@pytest.mark.parametrize(("value", "expected"), VECTORS)
def test_fixed_vectors(value: JSONValue, expected: bytes) -> None:
    assert canonical_json(value) == expected


def test_payload_hash_of_empty_object() -> None:
    # SHA-256 of the two bytes "{}", a widely published value.
    expected = "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a"
    assert payload_hash({}) == expected


@pytest.mark.parametrize(
    "value",
    [
        1.5,
        0.0,
        float("nan"),
        float("inf"),
        {"a": [1, {"b": 2.0}]},
        (1, 2),
        {1, 2},
        Decimal("1.5"),
        datetime(2026, 1, 1, tzinfo=UTC),
        b"bytes",
        {1: "int key"},
        {None: "none key"},
    ],
)
def test_rejects_unsafe_values(value: object) -> None:
    with pytest.raises(CanonicalJSONError):
        canonical_json(value)  # type: ignore[arg-type]  # deliberately invalid input


def test_rejection_names_the_path() -> None:
    with pytest.raises(CanonicalJSONError, match=r"\$\.a\[1\]\.b"):
        canonical_json({"a": [1, {"b": 2.0}]})  # type: ignore[dict-item]  # invalid on purpose


def test_lone_surrogate_is_refused() -> None:
    with pytest.raises(UnicodeEncodeError):
        canonical_json("\ud800")


json_values = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(alphabet=st.characters(codec="utf-8")),
    lambda children: st.lists(children) | st.dictionaries(st.text(), children),
    max_leaves=25,
)


@given(json_values)
def test_round_trips_through_a_standard_parser(value: JSONValue) -> None:
    assert json.loads(canonical_json(value).decode("utf-8")) == value


@given(st.dictionaries(st.text(), st.integers(), min_size=2))
def test_key_insertion_order_does_not_matter(value: dict[str, int]) -> None:
    reversed_value: dict[str, JSONValue] = dict(reversed(list(value.items())))
    assert canonical_json(reversed_value) == canonical_json(dict(value))


@given(json_values)
def test_payload_hash_is_sha256_of_canonical_bytes(value: JSONValue) -> None:
    assert payload_hash(value) == hashlib.sha256(canonical_json(value)).hexdigest()
