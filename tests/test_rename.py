import shutil
import subprocess
from pathlib import Path

import pytest

from scripts.rename import OLD_NAME, ROOT, project_files, rename

# Finds spellings of the old name that the script does not know about, too.
ANY_OLD_NAME = r"data[-_ ]?uploads?\b|data[-_ ]?upload[-_ ]?template"


@pytest.fixture
def copy(tmp_path: Path) -> Path:
    """Returns a copy of this repository, without what Git ignores."""
    for path in project_files(ROOT):
        target = tmp_path / path.relative_to(ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(path, target)
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True)
    return tmp_path


def test_rename_leaves_no_trace_of_the_old_name(copy: Path):
    rename(copy, "invoice-api")

    search = ["grep", "-rniE", ANY_OLD_NAME, ".", "--exclude-dir=.git"]
    found = subprocess.run(search, cwd=copy, capture_output=True, text=True)
    assert found.stdout == ""
    assert [path for path in copy.rglob("*") if OLD_NAME.search(path.name)] == []


def test_rename_moves_the_package(copy: Path):
    rename(copy, "invoice-api")

    assert (copy / "src/invoice_api/main.py").is_file()
    assert "from invoice_api." in (copy / "tests/conftest.py").read_text()


def test_new_name_may_contain_the_old_one(copy: Path):
    rename(copy, "data-uploads-api")

    assert 'name = "data-uploads-api"' in (copy / "pyproject.toml").read_text()
    assert (copy / "src/data_uploads_api/main.py").is_file()


def test_rename_removes_itself(copy: Path):
    rename(copy, "invoice-api")

    assert not (copy / "scripts/rename.py").exists()
    assert not (copy / "tests/test_rename.py").exists()
    assert "rename = " not in (copy / "pyproject.toml").read_text()
    assert "pixi run rename" not in (copy / "README.md").read_text()
