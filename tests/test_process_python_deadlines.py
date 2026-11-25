#!/usr/bin/env python3
"""Tests for src/process-python-deadlines.py using real sample data.

Run from the project folder:

    python3 -m unittest discover -s tests -v

Offline. ``tests/fixtures/python-deadlines/conferences.sample.yml`` is a real
slice of the upstream YAML.
"""
from __future__ import annotations

import datetime
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "python-deadlines"
sys.path.insert(0, str(ROOT / "src"))

import config
from cfp import CFP, CFPFilters
from source_api import SourceContext


def load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


ppd = load_module(ROOT / "src" / "process-python-deadlines.py", "ppd")

SAMPLE = (FIX / "conferences.sample.yml").read_text(encoding="utf-8")

CUTOFF = datetime.date(2026, 10, 1)
TODAY = datetime.date(2026, 11, 2)


class TestParseDate(unittest.TestCase):
    def test_accepts_the_shapes_in_the_source(self) -> None:
        self.assertEqual(ppd._parse_date("2026-12-11 17:00:00"), datetime.date(2026, 12, 11))
        self.assertEqual(ppd._parse_date("2027-04-16"), datetime.date(2027, 4, 16))
        self.assertEqual(ppd._parse_date(datetime.date(2027, 4, 16)), datetime.date(2027, 4, 16))

    def test_rejects_empty_and_garbage(self) -> None:
        self.assertIsNone(ppd._parse_date(""))
        self.assertIsNone(ppd._parse_date(None))
        self.assertIsNone(ppd._parse_date("next spring"))


class TestCollectRows(unittest.TestCase):
    def setUp(self) -> None:
        def fake_fetch(url, cache_path=None, cache_key=None, offline=False):
            return SAMPLE

        self._orig = ppd._fetch_text
        ppd._fetch_text = fake_fetch

    def tearDown(self) -> None:
        ppd._fetch_text = self._orig

    def test_keeps_only_entries_with_a_future_cfp_and_a_link(self) -> None:
        rows = ppd.collect_rows(CUTOFF, TODAY, None)
        by_name = {r["name"]: r for r in rows}
        # PyCon Côte d'Ivoire has a cfp but no cfp_link -> skipped.
        self.assertNotIn("PyCon Côte d’Ivoire", by_name)

    def test_shared_pretalx_url_stays_two_rows(self) -> None:
        rows = ppd.collect_rows(CUTOFF, TODAY, None)
        names = [r["name"] for r in rows]
        self.assertIn("PyTexas", names)
        self.assertIn("Python Community Leadership Summit", names)

    def test_row_shape(self) -> None:
        rows = ppd.collect_rows(CUTOFF, TODAY, None)
        pytexas = next(r for r in rows if r["name"] == "PyTexas")
        self.assertEqual(pytexas["cfp_close"], "2026-12-11")
        self.assertEqual(pytexas["event_date"], "2027-04-16")
        self.assertEqual(pytexas["location"], "Austin, USA")
        self.assertEqual(pytexas["cfp_url"], "https://pretalx.com/pytexas-2027/cfp")
        self.assertEqual(pytexas["event_url"], "https://www.pytexas.org/2027/")
        self.assertEqual(pytexas["topics"], ["py"])

    def test_dedupe_by_name_and_close_date(self) -> None:
        # Fixture has no exact duplicate; ensure count is stable.
        rows = ppd.collect_rows(CUTOFF, TODAY, None)
        keys = [(r["name"], r["cfp_close"]) for r in rows]
        self.assertEqual(len(keys), len(set(keys)))

    def test_broad_mode_keeps_historical_cfps(self) -> None:
        historical = SAMPLE + """\
- conference: Historic Python Conf
  year: 2020
  link: https://historic.example/
  cfp_link: https://historic.example/cfp
  cfp: '2020-01-01 23:59:00'
  place: Online
  start: 2020-06-01
  sub: PY
"""
        with mock.patch.object(ppd, "_fetch_text", return_value=historical):
            filtered = ppd.collect_rows(CUTOFF, TODAY, None)
            broad = ppd.collect_rows(CUTOFF, TODAY, None, apply_filters=False)

        self.assertNotIn("Historic Python Conf", {row["name"] for row in filtered})
        row = next(row for row in broad if row["name"] == "Historic Python Conf")
        self.assertEqual(row["cfp_close"], "2020-01-01")

    def test_collection_can_bypass_configured_topic_filters(self) -> None:
        with mock.patch.object(config, "IGNORE_TOPICS", ["pytexas"]):
            filtered = ppd.collect_rows(CUTOFF, TODAY, None)
            unfiltered = ppd.collect_rows(
                CUTOFF, TODAY, None, apply_filters=False
            )

        self.assertNotIn("PyTexas", {row["name"] for row in filtered})
        self.assertIn("PyTexas", {row["name"] for row in unfiltered})
        self.assertEqual(len(unfiltered), len(filtered) + 1)


class TestPythonDeadlinesSource(unittest.TestCase):
    def test_get_cfps_adapts_rows_and_forwards_context_and_filters(self) -> None:
        row = {
            "name": "PyTexas",
            "event_date": "2027-04-16",
            "location": "Austin, USA",
            "country": "",
            "cfp_close": "2026-12-11",
            "topics": ["py"],
            "event_url": "https://www.pytexas.org/2027/",
            "cfp_url": "https://pretalx.com/pytexas-2027/cfp",
            "source": "python-deadlines",
        }
        excluded = {
            **row,
            "name": "Excluded Python Conf",
            "topics": ["excluded"],
            "cfp_url": "https://pretalx.com/excluded-python-conf/cfp",
        }
        context = SourceContext(
            cache=Path("cache/python-deadlines"),
            input_dir=Path("input"),
            offline=True,
        )
        filters = CFPFilters(
            as_of=TODAY,
            close_on_or_after=CUTOFF,
            excluded_topics=frozenset({"excluded"}),
            apply_source_filters=True,
        )
        source = ppd.PythonDeadlinesSource(context)

        with mock.patch.object(
            ppd, "collect_rows", return_value=[row, excluded]
        ) as collect:
            cfps = source.get_cfps(filters)

        self.assertIs(source.context, context)
        collect.assert_called_once_with(
            CUTOFF,
            TODAY,
            context.cache,
            offline=True,
            apply_filters=True,
        )
        self.assertEqual(len(cfps), 1)
        self.assertIsInstance(cfps[0], CFP)
        cfp = cfps[0]
        self.assertEqual(cfp.name, row["name"])
        self.assertEqual(cfp.source, "python-deadlines")
        self.assertEqual(cfp.event_date, datetime.date(2027, 4, 16))
        self.assertEqual(cfp.cfp_close, datetime.date(2026, 12, 11))
        self.assertEqual(cfp.location, row["location"])
        self.assertIsNone(cfp.country)
        self.assertEqual(cfp.topics, ("py",))
        self.assertEqual(cfp.event_url, row["event_url"])
        self.assertEqual(cfp.cfp_url, row["cfp_url"])


if __name__ == "__main__":
    unittest.main(verbosity=2)