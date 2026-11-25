#!/usr/bin/env python3
"""Tests for source metadata and legacy collection compatibility."""
from __future__ import annotations

import datetime
import sys
import tempfile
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
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.context = sources.RunContext(
            today=datetime.date(2026, 11, 12),
            cutoff=datetime.date(2026, 10, 13),
            cache=root / "cache",
            input_dir=root / "input",
            offline=True,
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_writer_and_wrapper_share_one_source_priority(self) -> None:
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

    def test_run_context_separates_runtime_dependencies(self) -> None:
        source_context = self.context.source_context()
        self.assertEqual(source_context.cache, self.context.cache)
        self.assertEqual(source_context.input_dir, self.context.input_dir)
        self.assertTrue(source_context.offline)

    def test_current_and_broad_filter_translation(self) -> None:
        current = sources.filters_for(self.context)
        self.assertEqual(current.as_of, self.context.today)
        self.assertEqual(current.close_on_or_after, self.context.cutoff)
        self.assertTrue(current.apply_source_filters)
        self.assertFalse(current.include_closed)
        broad = sources.filters_for(self.context, apply_filters=False)
        self.assertFalse(broad.apply_source_filters)
        self.assertTrue(broad.include_closed)
        self.assertIsNone(broad.close_on_or_after)

    def test_collect_source_uses_typed_contract_and_returns_legacy_rows(self) -> None:
        source = mock.Mock()
        source.get_cfps.return_value = [
            CFP(
                name="Example",
                source="cfp.ninja",
                cfp_close=datetime.date(2027, 1, 1),
            )
        ]
        with mock.patch.object(sources, "create_source", return_value=source) as create:
            rows = sources.collect_source("cfp.ninja", self.context)
        create.assert_called_once_with("cfp.ninja", self.context.source_context())
        filters = source.get_cfps.call_args.args[0]
        self.assertIsInstance(filters, CFPFilters)
        self.assertEqual(filters.close_on_or_after, self.context.cutoff)
        self.assertTrue(filters.apply_source_filters)
        self.assertEqual(rows[0]["source"], "cfp.ninja")
        self.assertEqual(rows[0]["cfp_close"], "2027-01-01")

    def test_agentconfs_ranks_above_confs_tech(self) -> None:
        self.assertLess(
            sources.SOURCE_PRIORITY["agentconfs"],
            sources.SOURCE_PRIORITY["confs.tech"],
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
