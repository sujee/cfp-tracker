#!/usr/bin/env python3
"""Contract and integration tests for the standalone dummy source."""
from __future__ import annotations

import datetime
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cfp import CFP, CFPFilters
from dummy_source import DummySource
from source_api import SourceContext, get_cfps
import sources


TODAY = datetime.date(2026, 11, 24)


def source() -> DummySource:
    return DummySource(SourceContext(cache=Path("cache"), input_dir=Path("input")))


class DummySourceTest(unittest.TestCase):
    def test_broad_collection_returns_deterministic_typed_cfps(self) -> None:
        first = source().get_cfps(CFPFilters.all(TODAY))
        second = source().get_cfps(CFPFilters.all(TODAY))
        self.assertEqual(len(first), 4)
        self.assertTrue(all(isinstance(cfp, CFP) for cfp in first))
        self.assertTrue(all(cfp.source == "dummy" for cfp in first))
        self.assertEqual(first, second)

    def test_current_collection_applies_cutoff_and_closed_filters(self) -> None:
        filters = CFPFilters.current(TODAY, datetime.date(2026, 6, 1))
        cfps = source().get_cfps(filters)
        self.assertEqual(
            [cfp.name for cfp in cfps],
            ["Dummy Python Conf 2027", "Dummy Unscheduled Meetup"],
        )
        self.assertIsNone(cfps[1].event_date)
        self.assertIsNone(cfps[1].cfp_close)
        self.assertEqual(cfps[1].event_date_value, "TBA")
        self.assertEqual(cfps[1].cfp_close_value, "Unstated")

    def test_broad_mode_applies_custom_cutoff_and_topic_filters(self) -> None:
        filters = CFPFilters(
            as_of=TODAY,
            close_on_or_after=datetime.date(2026, 1, 1),
            excluded_topics=frozenset({"PYTHON"}),
        )
        cfps = source().get_cfps(filters)
        self.assertEqual(
            [cfp.name for cfp in cfps],
            ["Dummy Closed Workshop 2027", "Dummy Unscheduled Meetup"],
        )

    def test_common_coordinator_exposes_typed_cfps(self) -> None:
        collection = get_cfps([source()], CFPFilters.all(TODAY))
        self.assertEqual(len(collection.cfps), 4)
        self.assertEqual(len(collection.by_source["dummy"]), 4)
        self.assertEqual(collection.cfps[0].source, "dummy")
        self.assertEqual(collection.cfps[0].languages, ())
        self.assertEqual(collection.cfps[0].benefits, ())

    def test_source_is_unregistered_by_default(self) -> None:
        self.assertNotIn("dummy", sources.SOURCE_NAMES)

    def test_source_can_be_registered_without_source_specific_dispatch(self) -> None:
        registration = sources.SourceSpec(
            "dummy", "dummy_source.py", 99, "DummySource"
        )
        context = SourceContext(cache=Path("cache"), input_dir=Path("input"))
        with (
            mock.patch.dict(sources._SPECS, {"dummy": registration}),
            mock.patch.dict(sources._MODULES),
        ):
            registered = sources.create_source("dummy", context)
        self.assertEqual(type(registered).__name__, "DummySource")
        self.assertEqual(registered.name, "dummy")
        self.assertEqual(len(registered.get_cfps(CFPFilters.all(TODAY))), 4)


if __name__ == "__main__":
    unittest.main(verbosity=2)
