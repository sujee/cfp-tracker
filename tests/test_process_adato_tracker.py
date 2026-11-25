#!/usr/bin/env python3
"""Tests for src/process-adato-tracker.py using a real slice of the tracker page.

Run from the project folder:

    python3 -m unittest discover -s tests -v

Offline. ``tests/fixtures/adato-tracker/cfp-tracker.sample.html`` is a small,
real slice of the ``tablesorter`` table from
https://adatosystems.com/cfp-tracker/ (regenerate with
``tests/fixtures/extract_fixtures.py``), so the tests see the real shapes: an
eight-column table of clean ISO dates, ``VIRTUAL`` city rows, and HTML entities
in names (``&#8211;``, ``&#39;``).
"""
from __future__ import annotations

import datetime
import importlib.util
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "adato-tracker"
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


pat = load_module(ROOT / "src" / "process-adato-tracker.py", "pat")

PAGE = (FIX / "cfp-tracker.sample.html").read_text(encoding="utf-8")

CUTOFF = datetime.date(2026, 11, 1)
TODAY = datetime.date(2026, 11, 6)

# Names the fixture carries, kept so the assertions stay readable.
VIRTUAL_NAME = ".NET Conf 2026 | Building the Next Generation of .NET Applications"


class TestParseDate(unittest.TestCase):
    def test_accepts_clean_iso(self) -> None:
        self.assertEqual(pat._parse_date("2027-04-01"), datetime.date(2027, 4, 1))
        self.assertEqual(pat._parse_date(" 2026-11-06 "), datetime.date(2026, 11, 6))

    def test_rejects_empty_and_garbage(self) -> None:
        self.assertIsNone(pat._parse_date(""))
        self.assertIsNone(pat._parse_date(None))
        self.assertIsNone(pat._parse_date("Dec 2026"))
        self.assertIsNone(pat._parse_date("2026-11-06T00:00:00"))


class TestFetchCache(unittest.TestCase):
    def test_online_fetch_refreshes_an_existing_cache_atomically(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            dest = cache / pat.CACHE_NAME
            dest.write_text("stale", encoding="utf-8")
            response = io.BytesIO(PAGE.encode("utf-8"))
            with mock.patch("http_cache.urllib.request.urlopen", return_value=response) as fetch:
                result = pat._fetch_page(cache)
            self.assertEqual(result, PAGE)
            self.assertEqual(dest.read_text(encoding="utf-8"), PAGE)
            self.assertEqual(list(cache.glob("*.tmp")), [])
            fetch.assert_called_once()

    def test_fetch_error_uses_and_reports_valid_cached_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            (cache / pat.CACHE_NAME).write_text(PAGE, encoding="utf-8")
            with (
                mock.patch("http_cache.urllib.request.urlopen", side_effect=OSError("down")),
                redirect_stderr(io.StringIO()) as errors,
            ):
                result = pat._fetch_page(cache)
            self.assertEqual(result, PAGE)
            self.assertIn("cache fallback", errors.getvalue())

    def test_schema_invalid_live_html_preserves_the_cached_page(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            dest = cache / pat.CACHE_NAME
            dest.write_text(PAGE, encoding="utf-8")
            response = io.BytesIO(b"<html><body>temporarily unavailable</body></html>")
            with (
                mock.patch("http_cache.urllib.request.urlopen", return_value=response),
                redirect_stderr(io.StringIO()),
            ):
                result = pat._fetch_page(cache)
            self.assertEqual(result, PAGE)
            self.assertEqual(dest.read_text(encoding="utf-8"), PAGE)

    def test_offline_rejects_a_changed_nonempty_table_row(self) -> None:
        changed = (
            '<table class="tablesorter"><tbody><tr>'
            "<td>Changed</td><td>Structure</td><td>Row</td>"
            "</tr></tbody></table>"
        )
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            (cache / pat.CACHE_NAME).write_text(changed, encoding="utf-8")
            with mock.patch("http_cache.urllib.request.urlopen") as fetch:
                with self.assertRaisesRegex(ValueError, "expected 8 columns"):
                    pat._fetch_page(cache, offline=True)
            fetch.assert_not_called()

    def test_offline_reads_cache_without_touching_the_network(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            (cache / pat.CACHE_NAME).write_text(PAGE, encoding="utf-8")
            with mock.patch("http_cache.urllib.request.urlopen") as fetch:
                result = pat._fetch_page(cache, offline=True)
            self.assertEqual(result, PAGE)
            fetch.assert_not_called()

    def test_malformed_cache_is_not_a_silent_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            (cache / pat.CACHE_NAME).write_bytes(b"\xff")
            with mock.patch("http_cache.urllib.request.urlopen", side_effect=OSError("down")):
                with self.assertRaisesRegex(ValueError, "cache fallback is unavailable"):
                    pat._fetch_page(cache)


class TestTableParser(unittest.TestCase):
    def test_only_the_tablesorter_table_is_read(self) -> None:
        html = (
            '<table class="other"><tr><td>not me</td></tr></table>'
            + PAGE
        )
        rows = pat._parse_rows(html)
        names = {cells[0][0] for cells in rows}
        self.assertNotIn("not me", names)
        self.assertIn(VIRTUAL_NAME, names)

    def test_link_text_is_dropped_and_hrefs_kept(self) -> None:
        rows = pat._parse_rows(PAGE)
        first = next(c for c in rows if c[0][0] == VIRTUAL_NAME)
        self.assertEqual(first[6][0], "Link")  # event cell text, not the URL
        self.assertTrue(first[6][1].startswith("https://"))
        self.assertTrue(first[7][1].startswith("https://"))

    def test_valid_empty_tablesorter_table_is_not_an_error(self) -> None:
        html = '<table class="tablesorter"><thead></thead><tbody></tbody></table>'
        self.assertEqual(pat._parse_rows(html), [])
        self.assertTrue(pat._validate_page(html))

    def test_missing_tablesorter_table_fails(self) -> None:
        with self.assertRaisesRegex(ValueError, "tablesorter"):
            pat._parse_rows('<table class="other"><tbody></tbody></table>')


class TestRepairMojibake(unittest.TestCase):
    def test_repairs_double_encoded_latin1(self) -> None:
        self.assertEqual(pat._repair_mojibake("Castell\u00c3\u00b3n"), "Castellón")
        self.assertEqual(pat._repair_mojibake("\u00c3\u0085rhus"), "Århus")

    def test_repairs_a_run_next_to_a_non_latin1_character(self) -> None:
        value = "Global Power Platform Bootcamp 2027 \u2013 Castell\u00c3\u00b3n"
        self.assertEqual(
            pat._repair_mojibake(value),
            "Global Power Platform Bootcamp 2027 \u2013 Castellón",
        )

    def test_repairs_double_encoded_chains(self) -> None:
        self.assertEqual(pat._repair_mojibake("\u00c3\u0083\u00c2\u00a9"), "é")

    def test_valid_unicode_is_unchanged(self) -> None:
        for value in ("Castellón", "Århus", "Global AI Summit \u2013 Ōsaka", "Café", ""):
            self.assertEqual(pat._repair_mojibake(value), value)


class TestCollectCfps(unittest.TestCase):
    def setUp(self) -> None:
        self._orig = pat._fetch_page
        pat._fetch_page = lambda cache_path=None, offline=False: PAGE
        # Fixture expectations must not depend on a developer's local config.
        self._ignore_patch = mock.patch.object(
            config, "IGNORE_TOPICS", ["bitcoin", "mobile"]
        )
        self._ignore_patch.start()

    def tearDown(self) -> None:
        self._ignore_patch.stop()
        pat._fetch_page = self._orig

    def test_keeps_only_entries_with_a_deadline_on_or_after_cutoff(self) -> None:
        cfps = pat._collect_cfps(CUTOFF, TODAY, None)
        # Every fixture deadline is >= 2026-11-01, so all non-ignored CFPs survive.
        self.assertEqual(len(cfps), 8)

        late = pat._collect_cfps(datetime.date(2026, 11, 8), TODAY, None)
        names = {cfp.name for cfp in late}
        self.assertIn("AI Agents Day", names)
        self.assertNotIn("Analytics and Data Summit 2027", names)  # closed 11-07

    def test_ignored_names_are_dropped(self) -> None:
        cfps = pat._collect_cfps(CUTOFF, TODAY, None)
        names = {cfp.name for cfp in cfps}
        self.assertNotIn("Dakar Bitcoin Days IV", names)  # IGNORE_TOPICS: bitcoin
        self.assertNotIn("Mobile Makers", names)          # IGNORE_TOPICS: mobile

    def test_collection_can_bypass_configured_topic_filters(self) -> None:
        cfps = pat._collect_cfps(CUTOFF, TODAY, None, apply_filters=False)
        names = {cfp.name for cfp in cfps}
        self.assertIn("Dakar Bitcoin Days IV", names)
        self.assertIn("Mobile Makers", names)
        self.assertEqual(len(cfps), 10)

    def test_broad_mode_keeps_every_historical_table_cfp(self) -> None:
        cutoff = datetime.date(2030, 1, 1)
        self.assertEqual(pat._collect_cfps(cutoff, TODAY, None), [])
        cfps = pat._collect_cfps(cutoff, TODAY, None, apply_filters=False)
        self.assertEqual(len(cfps), 10)
        self.assertIn(datetime.date(2026, 11, 7), {cfp.cfp_close for cfp in cfps})

    def test_virtual_row_becomes_online(self) -> None:
        cfps = pat._collect_cfps(CUTOFF, TODAY, None)
        cfp = next(cfp for cfp in cfps if cfp.name == VIRTUAL_NAME)
        self.assertEqual(cfp.location, "Online")
        self.assertEqual(cfp.country, "Online")

    def test_city_and_state_join_into_location(self) -> None:
        cfps = pat._collect_cfps(CUTOFF, TODAY, None)
        cfp = next(cfp for cfp in cfps if cfp.name == "Community Networks Conference")
        self.assertEqual(cfp.location, "Seattle, WA")
        self.assertIsNone(cfp.country)
        self.assertEqual(cfp.event_date, datetime.date(2026, 11, 20))
        self.assertEqual(cfp.cfp_close, datetime.date(2026, 11, 7))
        self.assertTrue(cfp.cfp_url.startswith("https://sessionize.com/"))

    def test_html_entities_are_decoded_in_names(self) -> None:
        cfps = pat._collect_cfps(CUTOFF, TODAY, None)
        names = {cfp.name for cfp in cfps}
        self.assertIn("Global AI Sarasota \u2013 Kickoff", names)
        self.assertIn("SOAHR 2027 \u2013 SHRM-Atlanta's Annual Conference", names)

    def test_mojibake_location_is_repaired_before_writing(self) -> None:
        html = (
            '<table class="tablesorter"><tbody><tr>'
            '<td>Data Platform Next Step</td><td>\u00c3\u0085rhus</td><td></td>'
            '<td>2027-05-03</td><td>2027-05-04</td><td>2027-01-13</td>'
            '<td><a href="https://dataplatformnextstep.com">Link</a></td>'
            '<td><a href="https://sessionize.com/data-platform-next-step">Link</a></td>'
            '</tr></tbody></table>'
        )
        pat._fetch_page = lambda cache_path=None, offline=False: html
        cfps = pat._collect_cfps(CUTOFF, TODAY, None)
        self.assertEqual(len(cfps), 1)
        self.assertEqual(cfps[0].location, "Århus")

    def test_mojibake_name_beside_an_en_dash_is_repaired(self) -> None:
        html = (
            '<table class="tablesorter"><tbody><tr>'
            '<td>Global Power Platform Bootcamp 2027 &#8211; CastellÃ³n</td>'
            '<td>CastellÃ³ de la Plana</td><td></td>'
            '<td>2027-02-20</td><td>2027-02-20</td><td>2027-01-18</td>'
            '<td><a href="https://www.powerplatformcastellon.es">Link</a></td>'
            '<td><a href="https://sessionize.com/global-power-platform-bootcamp-castellon-2027">Link</a></td>'
            '</tr></tbody></table>'
        )
        pat._fetch_page = lambda cache_path=None, offline=False: html
        cfps = pat._collect_cfps(CUTOFF, TODAY, None)
        self.assertEqual(len(cfps), 1)
        self.assertEqual(
            cfps[0].name, "Global Power Platform Bootcamp 2027 \u2013 Castellón"
        )
        self.assertEqual(cfps[0].location, "Castelló de la Plana")

    def test_same_name_and_deadline_is_deduped(self) -> None:
        row = (
            "<tr><td>Repeat Conf 2027</td><td>VIRTUAL</td><td></td>"
            "<td>2027-04-01</td><td>2027-04-01</td><td>2026-11-20</td>"
            '<td><a href="https://example.test/e">Link</a></td>'
            '<td><a href="https://example.test/cfp">Link</a></td></tr>'
        )
        pat._fetch_page = lambda cache_path=None, offline=False: (
            '<table class="tablesorter"><tbody>' + row + row + "</tbody></table>"
        )
        cfps = pat._collect_cfps(CUTOFF, TODAY, None)
        self.assertEqual(len([cfp for cfp in cfps if cfp.name == "Repeat Conf 2027"]), 1)

    def test_results_are_sorted_by_deadline(self) -> None:
        cfps = pat._collect_cfps(CUTOFF, TODAY, None)
        closes = [cfp.cfp_close for cfp in cfps]
        self.assertEqual(closes, sorted(closes))

    def test_topics_and_benefits_are_empty(self) -> None:
        cfp = pat._collect_cfps(CUTOFF, TODAY, None)[0]
        self.assertEqual(cfp.topics, ())
        self.assertEqual(cfp.benefits, ())
        self.assertEqual(cfp.languages, ())

    def test_valid_empty_table_produces_no_cfps(self) -> None:
        pat._fetch_page = lambda cache_path=None, offline=False: (
            '<table class="tablesorter"><thead></thead><tbody></tbody></table>'
        )
        self.assertEqual(pat._collect_cfps(CUTOFF, TODAY, None), [])

    def test_unexpected_nonempty_row_width_fails(self) -> None:
        pat._fetch_page = lambda cache_path=None, offline=False: (
            '<table class="tablesorter"><tbody><tr>'
            "<td>Changed</td><td>Structure</td><td>Row</td>"
            "</tr></tbody></table>"
        )
        with self.assertRaisesRegex(ValueError, "expected 8 columns"):
            pat._collect_cfps(CUTOFF, TODAY, None)


class TestAdatoTrackerSource(unittest.TestCase):
    def setUp(self) -> None:
        self.context = SourceContext(
            cache=Path("cache"), input_dir=Path("input"), offline=True
        )
        self.source = pat.AdatoTrackerSource(self.context)

    def test_get_cfps_forwards_arguments_and_returns_typed_results(self) -> None:
        filters = CFPFilters(
            as_of=TODAY,
            close_on_or_after=CUTOFF,
            excluded_topics=frozenset({"excluded"}),
            apply_source_filters=True,
        )
        cfps = [
            CFP(
                name="Typed Conference",
                source="adato-tracker",
                event_date=datetime.date(2027, 1, 10),
                cfp_close=datetime.date(2026, 12, 1),
                cfp_url="https://example.test/cfp",
            ),
            CFP(name="Excluded Conference", source="adato-tracker"),
        ]
        with mock.patch.object(pat, "_collect_cfps", return_value=cfps) as collect:
            result = self.source.get_cfps(filters)

        self.assertIs(self.source.context, self.context)
        collect.assert_called_once_with(
            CUTOFF,
            TODAY,
            self.context.cache,
            offline=True,
            apply_filters=True,
        )
        self.assertEqual(result, [cfps[0]])
        self.assertEqual(result[0].cfp_close, datetime.date(2026, 12, 1))

    def test_get_cfps_defaults_to_the_minimum_cutoff(self) -> None:
        filters = CFPFilters(as_of=TODAY)
        with mock.patch.object(pat, "_collect_cfps", return_value=[]) as collect:
            self.assertEqual(self.source.get_cfps(filters), [])

        collect.assert_called_once_with(
            datetime.date.min,
            TODAY,
            self.context.cache,
            offline=True,
            apply_filters=False,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
