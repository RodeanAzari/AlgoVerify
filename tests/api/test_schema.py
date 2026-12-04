"""The committed OpenAPI schema matches the code (docs/07).

Why it matters: the web app's types are generated from `api/openapi.json`. If the file
drifts from the API, the pages type-check against fields the server no longer sends.
"""

from api.schema import SCHEMA_PATH, schema_text


def test_committed_schema_matches_the_code() -> None:
    assert SCHEMA_PATH.read_text() == schema_text(), "run `make api-schema`"


def test_every_route_is_a_get() -> None:
    import json

    paths = json.loads(schema_text())["paths"]
    assert paths, "no routes in the schema"
    assert {method for ops in paths.values() for method in ops} == {"get"}
