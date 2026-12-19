"""Repository-relative note folders.

The repository root holds one symlink, ``cfps``, to the vault's CFP folder.
That folder contains ``data`` (live notes) and ``archived`` (archive). Run the
commands from the repository root so these relative defaults resolve there.
"""
from __future__ import annotations

from pathlib import Path

NOTES_ROOT = Path("cfps")
DATA_DIR = NOTES_ROOT / "data"
ARCHIVE_DIR = NOTES_ROOT / "archived"
