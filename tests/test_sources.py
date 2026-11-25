#!/usr/bin/env python3
"""Tests for source priorities, lazy source objects, and cutoff policy."""
from __future__ import annotations

import datetime
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cfp import CFP, CFPFilters
from source_api import SourceContext
import cfp_writer
import sources


class SourceRegistryTest(unittest.TestCase):
    def test_writer_and_registry_share_one_source_priority(self) -> None:
        self.assertEqual(cfp_writer.SOURCE_PRIORITY, sources.SOURCE_PRIORITY)
        self.assertEqual(len(sources.SOURCE_PRIORITY), len(sources.SOURCE_NAMES))

    def test_cutoff_uses_one_policy(self) -> None:
        self.assertEqual(
            sources.cutoff_for(datetime.date(2026, 11, 12), 2),
            datetime.date(2026, 9, 13),
        )
        self.assertEqual(
            sources.cutoff_for(datetime.date(2026, 11, 12), 99, 7),
            datetime.date(2026, 11, 5),
        )

    def test_lazy_registered_source_delegates_to_the_factory(self) -> None:
        context = SourceContext(cache=Path("cache"), input_dir=Path("input"), offline=True)
        selected = sources.RegisteredSource("manual", context)
        filters = CFPFilters.all(datetime.date(2026, 11, 12))
        expected = [CFP(name="Manual CFP", source="manual")]
        source = mock.Mock()
        source.get_cfps.return_value = expected
        with mock.patch.object(sources, "create_source", return_value=source) as create:
            result = selected.get_cfps(filters)
        create.assert_called_once_with("manual", context)
        source.get_cfps.assert_called_once_with(filters)
        self.assertEqual(result, expected)

    def test_agentconfs_ranks_above_confs_tech(self) -> None:
        self.assertLess(
            sources.SOURCE_PRIORITY["agentconfs"],
            sources.SOURCE_PRIORITY["confs.tech"],
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
