#!/usr/bin/env python3
"""Tests for the typed CFP model and shared consumer filters."""
from __future__ import annotations

import datetime
import sys
import unittest
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cfp import CFP, CFPFilters, apply_common_filters, cfp_from_row, cfp_to_row


class CFPRowConversionTest(unittest.TestCase):
    def test_round_trip_preserves_source_dates_and_extra_fields(self) -> None:
        row = {
            "name": "Example Conference 2027",
            "event_date": "2027-05-20",
            "location": "Paris",
            "country": "France",
            "cfp_close": "2027-01-02 23:59 AoE",
            "topics": ["ai", "robotics"],
            "languages": ["english"],
            "benefits": ["travel"],
            "event_url": "https://event.example",
            "cfp_url": "https://event.example/cfp",
            "source": "example",
            "event_type": "conference",
            "closed": True,
            "_legacy_event_year": "2026",
        }
        cfp = cfp_from_row(row)
        self.assertEqual(cfp.event_date, datetime.date(2027, 5, 20))
        self.assertEqual(cfp.cfp_close, datetime.date(2027, 1, 2))
        self.assertEqual(cfp.topics, ("ai", "robotics"))
        self.assertTrue(cfp.metadata["closed"])
        self.assertEqual(cfp_to_row(cfp), row)

    def test_unknown_dates_use_text_instead_of_sentinel_dates(self) -> None:
        row = {
            "name": "Unscheduled",
            "source": "manual",
            "event_date": "TBA",
            "cfp_close": "Early 2027",
        }
        cfp = cfp_from_row(row)
        self.assertIsNone(cfp.event_date)
        self.assertIsNone(cfp.cfp_close)
        self.assertEqual(cfp_to_row(cfp)["event_date"], "TBA")
        self.assertEqual(cfp_to_row(cfp)["cfp_close"], "Early 2027")

    def test_round_trip_preserves_empty_but_present_list_keys(self) -> None:
        row = {
            "name": "Example",
            "source": "example",
            "benefits": [],
            "languages": [],
        }
        converted = cfp_to_row(cfp_from_row(row))
        self.assertEqual(converted["benefits"], [])
        self.assertEqual(converted["languages"], [])

    def test_changed_typed_date_replaces_stale_source_text(self) -> None:
        original = cfp_from_row({
            "name": "Example",
            "source": "example",
            "cfp_close": "2027-01-02 23:59 AoE",
        })
        changed = replace(original, cfp_close=datetime.date(2027, 1, 3))
        self.assertEqual(cfp_to_row(changed)["cfp_close"], "2027-01-03")

    def test_direct_model_serializes_unknown_event_date_as_tba(self) -> None:
        row = cfp_to_row(CFP(name="Example", source="example"))
        self.assertEqual(row["event_date"], "TBA")
        self.assertEqual(row["cfp_close"], "")
        self.assertEqual(row["topics"], [])

    def test_metadata_mapping_is_read_only(self) -> None:
        cfp = CFP(name="Example", source="example", metadata={"closed": True})
        with self.assertRaises(TypeError):
            cfp.metadata["closed"] = False

    def test_required_identity_must_not_be_blank(self) -> None:
        with self.assertRaisesRegex(ValueError, "name"):
            CFP(name="", source="example")
        with self.assertRaisesRegex(ValueError, "source"):
            CFP(name="Example", source="")


class CommonFilterTest(unittest.TestCase):
    def cfp(self, name: str, close: datetime.date | None, **metadata) -> CFP:
        return CFP(
            name=name,
            source="example",
            cfp_close=close,
            topics=metadata.pop("topics", ()),
            metadata=metadata,
        )

    def test_cutoff_is_inclusive_and_unknown_close_is_retained(self) -> None:
        cutoff = datetime.date(2027, 1, 10)
        filters = CFPFilters(as_of=cutoff, close_on_or_after=cutoff)
        rows = [
            self.cfp("old", datetime.date(2027, 1, 9)),
            self.cfp("boundary", cutoff),
            self.cfp("unknown", None),
        ]
        self.assertEqual(
            [cfp.name for cfp in apply_common_filters(rows, filters)],
            ["boundary", "unknown"],
        )

    def test_explicitly_closed_and_topic_exclusions(self) -> None:
        today = datetime.date(2027, 1, 10)
        filters = CFPFilters(
            as_of=today,
            include_closed=False,
            excluded_topics=frozenset({"rust", "blocked"}),
        )
        rows = [
            self.cfp("RustConf", None),
            self.cfp("Topic match", None, topics=("Blocked AI",)),
            self.cfp("Closed", None, closed=True),
            self.cfp("Kept", None, topics=("python",)),
        ]
        self.assertEqual(
            [cfp.name for cfp in apply_common_filters(rows, filters)],
            ["Kept"],
        )

    def test_named_filter_constructors_are_explicit(self) -> None:
        today = datetime.date(2027, 1, 10)
        current = CFPFilters.current(today, today, {"AI"})
        self.assertTrue(current.apply_source_filters)
        self.assertFalse(current.include_closed)
        self.assertEqual(current.excluded_topics, frozenset({"ai"}))
        broad = CFPFilters.all(today)
        self.assertFalse(broad.apply_source_filters)
        self.assertTrue(broad.include_closed)
        self.assertIsNone(broad.close_on_or_after)


if __name__ == "__main__":
    unittest.main(verbosity=2)
