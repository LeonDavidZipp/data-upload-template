"""Helpers shared by the tests of the database interactors."""

from hashlib import sha256

import pytest

CONTENT = b"name,size\nAda,1\n"
SIZE_BYTES = len(CONTENT)
CONTENT_HASH = sha256(CONTENT).hexdigest()

PAGES = pytest.mark.parametrize(
    ("limit", "offset", "expected"),
    [
        (None, 0, slice(None)),
        (50, 0, slice(None)),
        (5, 0, slice(0, 5)),
        (2, 0, slice(0, 2)),
        (2, 1, slice(1, 3)),
        (2, 4, slice(4, 5)),
        (None, 3, slice(3, None)),
        (2, 5, slice(0, 0)),
        (2, 10, slice(0, 0)),
        (0, 0, slice(0, 0)),
    ],
)
"""Pages of a list of 5 items; ``expected`` slices the whole list in its order."""
