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

from cfp import CFP, CFPFilters, apply_common_filters, parse_date


class CFPModelTest(unittest.TestCase):
    def test_source_date_text_and_typed_dates_are_preserved(self) -> None:
        cfp = CFP(
            name="Example Conference 2027",
            source="example",
            event_date=datetime.date(2027, 5, 20),
            cfp_close=datetime.date(2027, 1, 2),
            cfp_close_text="2027-01-02 23:59 AoE",
            topics=("ai", "robotics"),
        )
        self.assertEqual(cfp.event_date_value, "2027-05-20")
        self.assertEqual(cfp.cfp_close_value, "2027-01-02 23:59 AoE")

    def test_changed_typed_date_replaces_stale_source_text(self) -> None:
        original = CFP(
            name="Example",
            source="example",
            cfp_close=datetime.date(2027, 1, 2),
            cfp_close_text="2027-01-02 23:59 AoE",
        )
        changed = replace(original, cfp_close=datetime.date(2027, 1, 3))
        self.assertEqual(changed.cfp_close_value, "2027-01-03")

    def test_unknown_dates_use_text_instead_of_sentinel_dates(self) -> None:
        cfp = CFP(
            name="Unscheduled",
            source="manual",
            event_date_text="TBA",
            cfp_close_text="Early 2027",
        )
        self.assertIsNone(cfp.event_date)
        self.assertIsNone(cfp.cfp_close)
        self.assertEqual(cfp.event_date_value, "TBA")
        self.assertEqual(cfp.cfp_close_value, "Early 2027")

    def test_missing_date_text_has_stable_defaults(self) -> None:
        cfp = CFP(name="Example", source="example")
        self.assertEqual(cfp.event_date_value, "TBA")
        self.assertEqual(cfp.cfp_close_value, "")

    def test_metadata_mapping_is_read_only(self) -> None:
        cfp = CFP(name="Example", source="example", metadata={"closed": True})
        with self.assertRaises(TypeError):
            cfp.metadata["closed"] = False

    def test_required_identity_must_not_be_blank(self) -> None:
        with self.assertRaisesRegex(ValueError, "name"):
            CFP(name="", source="example")
        with self.assertRaisesRegex(ValueError, "source"):
            CFP(name="Example", source="")

    def test_typed_date_fields_reject_strings(self) -> None:
        with self.assertRaisesRegex(TypeError, "cfp_close"):
            CFP(name="Example", source="example", cfp_close="2027-01-01")

    def test_parse_date_accepts_dates_datetimes_and_leading_iso_text(self) -> None:
        day = datetime.date(2027, 1, 2)
        self.assertEqual(parse_date(day), day)
        self.assertEqual(parse_date(datetime.datetime(2027, 1, 2, 3, 4)), day)
        self.assertEqual(parse_date("2027-01-02 23:59 AoE"), day)
        self.assertIsNone(parse_date("Early 2027"))
        self.assertIsNone(parse_date(None))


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
