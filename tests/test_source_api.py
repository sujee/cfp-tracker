#!/usr/bin/env python3
"""Tests for the reusable source-list API."""
from __future__ import annotations

import datetime
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import sources


def context() -> sources.RunContext:
    return sources.RunContext(
        today=datetime.date(2026, 11, 21),
        cutoff=datetime.date.min,
        cache=ROOT / "cache",
        input_dir=ROOT / "input",
    )


class TestCollectCFPs(unittest.TestCase):
    def test_registry_includes_every_general_and_academic_source(self) -> None:
        self.assertEqual(sources.SOURCE_NAMES, (
            "developers.events", "cfp.ninja", "python-deadlines", "agentconfs",
            "confs.tech", "adato-tracker", "open-tech-cfps",
            "realtime-embedded-conferences", "ieee-ras", "ccf-deadlines", "manual",
        ))

    def test_defaults_to_every_registered_source(self) -> None:
        def collect(name, run_context, *, apply_filters=True):
            self.assertIs(run_context, run)
            self.assertTrue(apply_filters)
            return [{"name": name}]

        run = context()
        with mock.patch.object(sources, "collect_source", side_effect=collect) as call:
            result = sources.collect_cfps(run)
        self.assertEqual(list(result.rows_by_source), list(sources.SOURCE_NAMES))
        self.assertEqual(call.call_count, len(sources.SOURCE_NAMES))
        self.assertEqual(result.errors, {})
        self.assertEqual(len(result.rows), len(sources.SOURCE_NAMES))

    def test_unfiltered_consumer_option_reaches_each_parser(self) -> None:
        with mock.patch.object(
            sources, "collect_source", return_value=[]
        ) as collect:
            sources.collect_cfps(
                context(), {"developers.events", "manual"}, apply_filters=False
            )
        self.assertEqual(collect.call_count, 2)
        for call in collect.call_args_list:
            self.assertFalse(call.kwargs["apply_filters"])

    def test_non_strict_collection_preserves_errors_and_other_rows(self) -> None:
        def collect(name, _context, *, apply_filters=True):
            if name == "cfp.ninja":
                raise OSError("offline")
            return [{"name": name, "source": name}]

        with mock.patch.object(sources, "collect_source", side_effect=collect):
            result = sources.collect_cfps(
                context(), ["developers.events", "cfp.ninja"], strict=False
            )
        self.assertEqual(len(result.rows_by_source["developers.events"]), 1)
        self.assertEqual(result.rows_by_source["cfp.ninja"], [])
        self.assertEqual(result.errors, {"cfp.ninja": "offline"})

    def test_strict_collection_stops_at_first_error(self) -> None:
        with mock.patch.object(sources, "collect_source", side_effect=ValueError("bad")):
            with self.assertRaisesRegex(ValueError, "bad"):
                sources.collect_cfps(context(), ["developers.events"])

    def test_collect_all_remains_a_strict_dict_wrapper(self) -> None:
        with mock.patch.object(
            sources, "collect_source", return_value=[{"name": "Example"}]
        ):
            result = sources.collect_all(["manual"], context())
        self.assertEqual(result, {"manual": [{"name": "Example"}]})


if __name__ == "__main__":
    unittest.main(verbosity=2)
