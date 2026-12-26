"""The API schema committed in ``openapi/`` must match what the app generates."""

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts" / "openapi.py"


@pytest.fixture(scope="module")
def generated(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Runs the export script in a fresh process and returns where it wrote.

    A separate process sees the schema exactly as ``pixi run -e dev openapi``
    does; in this one, other tests start the app, which adds the docs login.
    """
    directory = tmp_path_factory.mktemp("export")
    subprocess.run([sys.executable, SCRIPT], cwd=directory, check=True)
    return directory / "openapi"


@pytest.mark.parametrize("name", ["openapi.json", "openapi.yaml"])
def test_committed_schema_is_up_to_date(generated: Path, name: str):
    committed = ROOT / "openapi" / name

    assert committed.read_text() == (generated / name).read_text(), (
        f"openapi/{name} is out of date: run `pixi run -e dev openapi`"
    )
