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
        self.assertEqual(ppd.parse_date("2026-12-11 17:00:00"), datetime.date(2026, 12, 11))
        self.assertEqual(ppd.parse_date("2027-04-16"), datetime.date(2027, 4, 16))
        self.assertEqual(ppd.parse_date(datetime.date(2027, 4, 16)), datetime.date(2027, 4, 16))

    def test_rejects_empty_and_garbage(self) -> None:
        self.assertIsNone(ppd.parse_date(""))
        self.assertIsNone(ppd.parse_date(None))
        self.assertIsNone(ppd.parse_date("next spring"))


class TestCollectCfps(unittest.TestCase):
    def setUp(self) -> None:
        def fake_fetch(url, cache_path=None, cache_key=None, offline=False):
            return SAMPLE

        self._orig = ppd._fetch_text
        ppd._fetch_text = fake_fetch

    def tearDown(self) -> None:
        ppd._fetch_text = self._orig

    def test_keeps_only_entries_with_a_future_cfp_and_a_link(self) -> None:
        cfps = ppd._collect_cfps(CUTOFF, TODAY, None)
        by_name = {cfp.name: cfp for cfp in cfps}
        # PyCon Côte d'Ivoire has a cfp but no cfp_link -> skipped.
        self.assertNotIn("PyCon Côte d’Ivoire", by_name)

    def test_shared_pretalx_url_stays_two_cfps(self) -> None:
        cfps = ppd._collect_cfps(CUTOFF, TODAY, None)
        names = [cfp.name for cfp in cfps]
        self.assertIn("PyTexas", names)
        self.assertIn("Python Community Leadership Summit", names)

    def test_cfp_fields(self) -> None:
        cfps = ppd._collect_cfps(CUTOFF, TODAY, None)
        pytexas = next(cfp for cfp in cfps if cfp.name == "PyTexas")
        self.assertIsInstance(pytexas, CFP)
        self.assertEqual(pytexas.source, "python-deadlines")
        self.assertEqual(pytexas.cfp_close, datetime.date(2026, 12, 11))
        self.assertEqual(pytexas.event_date, datetime.date(2027, 4, 16))
        self.assertEqual(pytexas.location, "Austin, USA")
        self.assertIsNone(pytexas.country)
        self.assertEqual(pytexas.cfp_url, "https://pretalx.com/pytexas-2027/cfp")
        self.assertEqual(pytexas.event_url, "https://www.pytexas.org/2027/")
        self.assertEqual(pytexas.topics, ("py",))

    def test_dedupe_by_name_and_close_date(self) -> None:
        # Fixture has no exact duplicate; ensure count is stable.
        cfps = ppd._collect_cfps(CUTOFF, TODAY, None)
        keys = [(cfp.name, cfp.cfp_close) for cfp in cfps]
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
            filtered = ppd._collect_cfps(CUTOFF, TODAY, None)
            broad = ppd._collect_cfps(CUTOFF, TODAY, None, apply_filters=False)

        self.assertNotIn("Historic Python Conf", {cfp.name for cfp in filtered})
        cfp = next(cfp for cfp in broad if cfp.name == "Historic Python Conf")
        self.assertEqual(cfp.cfp_close, datetime.date(2020, 1, 1))

    def test_collection_can_bypass_configured_topic_filters(self) -> None:
        with mock.patch.object(config, "IGNORE_TOPICS", ["pytexas"]):
            filtered = ppd._collect_cfps(CUTOFF, TODAY, None)
            unfiltered = ppd._collect_cfps(
                CUTOFF, TODAY, None, apply_filters=False
            )

        self.assertNotIn("PyTexas", {cfp.name for cfp in filtered})
        self.assertIn("PyTexas", {cfp.name for cfp in unfiltered})
        self.assertEqual(len(unfiltered), len(filtered) + 1)


class TestPythonDeadlinesSource(unittest.TestCase):
    def test_get_cfps_filters_typed_results_and_forwards_context(self) -> None:
        item = CFP(
            name="PyTexas",
            source="python-deadlines",
            event_date=datetime.date(2027, 4, 16),
            cfp_close=datetime.date(2026, 12, 11),
            location="Austin, USA",
            topics=("py",),
            event_url="https://www.pytexas.org/2027/",
            cfp_url="https://pretalx.com/pytexas-2027/cfp",
        )
        excluded = CFP(
            name="Excluded Python Conf",
            source="python-deadlines",
            topics=("excluded",),
        )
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
            ppd, "_collect_cfps", return_value=[item, excluded]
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
        self.assertEqual(cfps, [item])
        self.assertIsInstance(cfps[0], CFP)


if __name__ == "__main__":
    unittest.main(verbosity=2)