"""Canonical JSON for ledger hashing.

The rules (docs/03-validation-pipeline.md, decision 0001):

- Object keys sorted by Unicode code point, no insignificant whitespace, UTF-8.
- Allowed values: dict with str keys, list, str, int, bool, None.
- Floats are refused. Float formatting differs between languages and versions,
  so a float in a hashed payload would make the chain unverifiable elsewhere.
  Encode a number that is not an integer as a decimal string before hashing.

Any other type raises ``CanonicalJSONError``; nothing is coerced silently.
"""

import hashlib
import json

type JSONValue = dict[str, JSONValue] | list[JSONValue] | str | int | bool | None


class CanonicalJSONError(TypeError):
    """A value cannot be represented in canonical JSON."""


def _check(value: object, path: str) -> None:
    # bool is a subclass of int, so it is accepted by the int branch as intended.
    if value is None or isinstance(value, str | int):
        return
    if isinstance(value, float):
        raise CanonicalJSONError(f"float at {path}: encode it as a decimal string")
    if isinstance(value, list):
        for i, item in enumerate(value):
            _check(item, f"{path}[{i}]")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise CanonicalJSONError(f"non-string key {key!r} at {path}")
            _check(item, f"{path}.{key}")
        return
    raise CanonicalJSONError(f"unsupported type {type(value).__name__} at {path}")


def canonical_json(value: JSONValue) -> bytes:
    """Return the canonical UTF-8 encoding of ``value``.

    Raises ``CanonicalJSONError`` for floats, non-string keys or other types.
    """
    _check(value, "$")
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return text.encode("utf-8")


def sha256_hex(data: bytes) -> str:
    """Lower-case hex SHA-256 of ``data``."""
    return hashlib.sha256(data).hexdigest()


def payload_hash(payload: JSONValue) -> str:
    """SHA-256 of the canonical JSON of an event payload."""
    return sha256_hex(canonical_json(payload))
