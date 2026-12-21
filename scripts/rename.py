"""Turns a copy of this template into a new project, by replacing its name.

Run it once, right after creating the project:

    pixi run rename invoices

It changes the name in every file, folder and file name, then removes itself, its
test, its task and its section in the README.
"""

import argparse
import importlib.util
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
NAME = re.compile(r"[a-z][a-z0-9]*(-[a-z0-9]+)*")
# Every spelling of the template's name. "data-uploads" is the Keycloak realm and the
# S3 bucket, and the start of the client names.
OLD_NAME = re.compile(
    "data-upload-template|data_upload_template|data upload template"
    "|data-uploads|Data Uploads|Data uploads"
)
README_SECTION = re.compile(
    r"<!-- BEGIN_TEMPLATE -->.*?<!-- END_TEMPLATE -->\n\n", re.DOTALL
)
RENAME_TASK = re.compile(r"^rename = .*\n", re.MULTILINE)


def rename(root: Path, name: str) -> None:
    """Replaces the template's name throughout a Git repository.

    Files that Git ignores are left alone, unless a renamed folder contains them.

    Args:
        root: The repository's folder.
        name: The new name, in lower case with hyphens, such as ``"my-invoices"``.
    """
    words = name.replace("-", " ")
    new_names = {
        "data-upload-template": name,
        "data_upload_template": name.replace("-", "_"),
        "data upload template": words,
        "data-uploads": name,
        "Data Uploads": words.title(),
        "Data uploads": words.capitalize(),
    }

    def replace(text: str) -> str:
        return OLD_NAME.sub(lambda match: new_names[match[0]], text)

    (root / "scripts/rename.py").unlink()
    (root / "tests/test_rename.py").unlink()
    _remove(root / "README.md", README_SECTION)
    _remove(root / "pyproject.toml", RENAME_TASK)

    files = project_files(root)
    for path in files:
        try:
            old = path.read_bytes().decode()
        except UnicodeDecodeError:
            continue  # Not a text file.
        if (new := replace(old)) != old:
            path.write_bytes(new.encode())

    # Folders and files whose own name changes, the most deeply nested first.
    paths = {parent for path in files for parent in (path, *path.parents)}
    for path in sorted(paths, key=lambda path: len(path.parts), reverse=True):
        if path.is_relative_to(root) and path != root:
            path.rename(path.with_name(replace(path.name)))


def project_files(root: Path) -> list[Path]:
    """Returns the repository's files, except deleted ones and those Git ignores."""
    listed = _git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    paths = {root / file for file in listed.split("\0") if file}
    return [path for path in paths if path.is_file() and not path.is_symlink()]


def _remove(path: Path, pattern: re.Pattern[str]) -> None:
    path.write_text(pattern.sub("", path.read_text()))


def _git(root: Path, *args: str) -> str:
    command = ["git", "-C", str(root), *args]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout


def main() -> None:
    """Checks the name given on the command line, then renames the project."""
    parser = argparse.ArgumentParser(description="Give the project its own name.")
    parser.add_argument("name", help="lower case with hyphens, such as invoices")
    name: str = parser.parse_args().name

    # The S3 bucket gets this name too, which has to be 3 to 63 characters long.
    if not NAME.fullmatch(name) or not 3 <= len(name) <= 63:
        parser.error("use 3 to 63 lower-case letters, digits and single hyphens")
    package = name.replace("-", "_")
    if importlib.util.find_spec(package) or package in {"tests", "scripts"}:
        parser.error(f"{package} is already the name of a Python module")
    if _git(ROOT, "status", "--porcelain"):
        parser.error("commit your changes first, so that you can undo the renaming")

    rename(ROOT, name)
    # The new name sorts differently among the imports, and changes line lengths.
    subprocess.run(["ruff", "check", "--fix", "--quiet"], cwd=ROOT)
    subprocess.run(["ruff", "format", "--quiet"], cwd=ROOT, check=True)
    print(f"Renamed the project to {name}. Check it with `git diff`, then commit.")
    print("Still to do by hand: the author in pyproject.toml, LICENSE.txt and TODO.md.")
    if (ROOT / ".env").exists():
        print("Your .env still has the old names: create it again from .env.example.")


if __name__ == "__main__":
    sys.exit(main())
