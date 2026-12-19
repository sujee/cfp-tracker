#!/usr/bin/env python3
"""Tests for the repository-relative note paths in src/paths.py."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import paths  # noqa: E402


class NotePathDefaultsTest(unittest.TestCase):
    def test_note_folders_live_under_the_cfps_symlink(self) -> None:
        self.assertEqual(paths.NOTES_ROOT, Path("cfps"))
        self.assertEqual(paths.DATA_DIR, Path("cfps/data"))
        self.assertEqual(paths.ARCHIVE_DIR, Path("cfps/archived"))


if __name__ == "__main__":
    unittest.main()
