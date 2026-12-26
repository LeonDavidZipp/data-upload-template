"""Writes the API schema to ``openapi/``, as JSON and as YAML, without starting the
service.

Run it with ``pixi run openapi``.
"""

import json
from pathlib import Path

import yaml

from data_upload_template.app.app import app

OUTPUT = Path("openapi")


def main() -> None:
    """Writes ``openapi.json`` and ``openapi.yaml``, with the same content."""
    schema = app.openapi()
    OUTPUT.mkdir(exist_ok=True)
    (OUTPUT / "openapi.json").write_text(json.dumps(schema, indent=4) + "\n")
    (OUTPUT / "openapi.yaml").write_text(
        yaml.safe_dump(schema, sort_keys=False, allow_unicode=True)
    )


if __name__ == "__main__":
    main()
