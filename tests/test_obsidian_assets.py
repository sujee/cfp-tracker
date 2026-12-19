#!/usr/bin/env python3
"""Keep the shipped Obsidian assets identical to the live vault copies.

The repo's ``obsidian/dashboard`` copies are portable examples. The vault is the
source of truth: a base edited in Obsidian must reach the repo copy. The tests
read the vault through the ``cfps`` symlink and skip when it is absent, so a
fresh clone still runs.
"""
from __future__ import annotations

import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD = ROOT / "obsidian" / "dashboard"


def vault_root() -> Path | None:
    """The vault root when ``cfps`` resolves into it, else ``None``."""
    link = ROOT / "cfps"
    if not link.exists():
        return None
    try:
        # <vault>/<topic>/cfps -> two levels up.
        return link.resolve().parents[1]
    except IndexError:
        return None


VAULT = vault_root()
VAULT_BASES = VAULT / "0-dashboard" / "bases" if VAULT else None
VAULT_REL = (
    (ROOT / "cfps").resolve().relative_to(VAULT).as_posix() if VAULT else ""
)

SHIPPED_BASES = ("cfps.base", "talks.base", "talk-submissions.base")


@unittest.skipUnless(VAULT_BASES and VAULT_BASES.is_dir(), "vault bases not reachable")
class VaultAssetSyncTest(unittest.TestCase):
    def test_shipped_bases_match_the_vault(self) -> None:
        assert VAULT_BASES is not None
        for name in SHIPPED_BASES:
            with self.subTest(base=name):
                self.assertEqual(
                    (DASHBOARD / name).read_bytes(),
                    (VAULT_BASES / name).read_bytes(),
                )

    def test_dashboard_matches_modulo_the_vault_relative_path(self) -> None:
        assert VAULT is not None
        vault_text = (VAULT / "0-dashboard" / "cfps-dashboard.md").read_text(
            encoding="utf-8"
        )
        repo_text = (DASHBOARD / "cfps-dashboard.md").read_text(encoding="utf-8")
        self.assertEqual(vault_text.replace(f"{VAULT_REL}/data", "cfps/data"), repo_text)


class ShippedBaseFormatTest(unittest.TestCase):
    def test_every_shipped_base_is_valid_yaml(self) -> None:
        bases = sorted(DASHBOARD.glob("*.base"))
        self.assertTrue(bases)
        for path in bases:
            with self.subTest(base=path.name):
                parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
                self.assertIsInstance(parsed, dict)


if __name__ == "__main__":
    unittest.main()
