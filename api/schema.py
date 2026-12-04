"""Write the viewer API's OpenAPI schema to `api/openapi.json` (docs/07: the schema is
generated from code and committed; the web app's types are generated from it).

Building the app connects to nothing, so this needs no database or store.
"""

import json
from pathlib import Path
from typing import Any

from api.app import create_app, reader_from
from api.settings import Settings

SCHEMA_PATH = Path(__file__).with_name("openapi.json")


def schema_text() -> str:
    schema: dict[str, Any] = create_app(reader_from(Settings.from_env())).openapi()
    return json.dumps(schema, indent=2, sort_keys=True) + "\n"


def main() -> None:
    SCHEMA_PATH.write_text(schema_text())


if __name__ == "__main__":
    main()
