#!/usr/bin/env python3
"""Tests for src/process-developer-events.py using real sample data.

Run from the project folder:

    python3 -m unittest discover -s tests -v

Offline. The fixtures under ``tests/fixtures/developers-events/`` are small,
verbatim slices of the live ``all-cfps.json`` / ``all-events.json`` (regenerate
with ``tests/fixtures/extract_fixtures.py``), so the tests see the real shapes:
epoch-ms dates, duplicate editions, event tags, online events.
"""
from __future__ import annotations

import copy
import datetime
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "developers-events"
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


pde = load_module(ROOT / "src" / "process-developer-events.py", "pde")

CFPS = json.loads((FIX / "all-cfps.sample.json").read_text(encoding="utf-8"))
EVENTS = json.loads((FIX / "all-events.sample.json").read_text(encoding="utf-8"))

CUTOFF = datetime.date(2026, 10, 1)
TODAY = datetime.date(2026, 11, 2)
EXPECTED = {
    "Dutch AI Conference",                        # 2026-12-18
    "DevFest 2026",                               # 2026-11-06
    "ContainerDays & AI Context London 2027",     # 2026-12-01
    "AI & Copilot Summit 01.-02. Juni 2027",      # 2026-12-21, online
    "AI Context New York 2027",                   # 2027-01-04
}


class TestFetchValidation(unittest.TestCase):
    def test_non_list_live_feed_preserves_the_cached_list(self) -> None:
        cached = [{"conf": {"name": "Cached"}}]
        cached_text = json.dumps(cached, indent=2)
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            dest = cache / "all-cfps.json"
            dest.write_text(cached_text, encoding="utf-8")
            response = io.BytesIO(b'{"message": "temporarily unavailable"}')
            with (
                mock.patch("http_cache.urllib.request.urlopen", return_value=response),
                redirect_stderr(io.StringIO()),
            ):
                result = pde.fetch_json(
                    cache, "all-cfps.json", pde.SRC_URLS["all-cfps.json"]
                )
            self.assertEqual(result, cached)
            self.assertEqual(dest.read_text(encoding="utf-8"), cached_text)

    def test_offline_rejects_a_non_list_cached_feed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            (cache / "all-events.json").write_text('{"message": "down"}', encoding="utf-8")
            with mock.patch("http_cache.urllib.request.urlopen") as fetch:
                with self.assertRaisesRegex(ValueError, "expected a JSON list"):
                    pde.fetch_json(
                        cache,
                        "all-events.json",
                        pde.SRC_URLS["all-events.json"],
                        offline=True,
                    )
            fetch.assert_not_called()


class TestCollectCfps(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # Fixture expectations must not depend on a developer's local config.
        cls._ignore_patch = mock.patch.object(config, "IGNORE_TOPICS", ["mobile"])
        cls._ignore_patch.start()

        def fake_fetch(cache_dir, filename, url, offline=False):
            return CFPS if filename == "all-cfps.json" else EVENTS

        cls._fetch_patch = mock.patch.object(pde, "fetch_json", side_effect=fake_fetch)
        cls._fetch_patch.start()
        cls.cfps = pde._collect_cfps(CUTOFF, Path("unused"))
        cls.by_name = {cfp.name: cfp for cfp in cls.cfps}

    @classmethod
    def tearDownClass(cls) -> None:
        cls._fetch_patch.stop()
        cls._ignore_patch.stop()

    def test_keeps_the_open_cfps(self) -> None:
        self.assertEqual(set(self.by_name), EXPECTED)
        self.assertTrue(all(isinstance(cfp, CFP) for cfp in self.cfps))

    def test_drops_long_closed_cfp(self) -> None:
        self.assertNotIn("HashiConf EU", self.by_name)  # 2019

    def test_drops_older_duplicate_edition_of_same_name(self) -> None:
        # Fixture has "Dutch AI Conference" twice: close 2025-12-19 (past) + 2026-12-18.
        dutch = [cfp for cfp in self.cfps if cfp.name == "Dutch AI Conference"]
        self.assertEqual(len(dutch), 1)
        self.assertEqual(dutch[0].cfp_url, "https://sessionize.com/dawn-conferences-2027/")

    def test_drops_ignored_topic_name(self) -> None:
        self.assertNotIn("Mobile Makers 2027", self.by_name)  # "mobile" in IGNORE_TOPICS

    def test_collection_can_bypass_configured_topic_filters(self) -> None:
        filtered = pde._collect_cfps(CUTOFF, Path("unused"))
        unfiltered = pde._collect_cfps(
            CUTOFF, Path("unused"), apply_filters=False
        )

        filtered_names = {cfp.name for cfp in filtered}
        unfiltered_names = {cfp.name for cfp in unfiltered}
        self.assertNotIn("Mobile Makers 2027", filtered_names)
        self.assertIn("Mobile Makers 2027", unfiltered_names)
        self.assertEqual(
            unfiltered_names - filtered_names,
            {"Mobile Makers 2027", "HashiConf EU"},
        )
        self.assertIn(
            datetime.date(2019, 3, 15),
            {cfp.cfp_close for cfp in unfiltered if cfp.name == "HashiConf EU"},
        )
        self.assertIn(
            datetime.date(2025, 12, 19),
            {
                cfp.cfp_close
                for cfp in unfiltered
                if cfp.name == "Dutch AI Conference"
            },
        )

    def test_event_without_a_cfp_is_not_collected(self) -> None:
        self.assertNotIn("STARWEST", self.by_name)  # present in all-events only

    def test_identical_duplicate_entry_is_deduped(self) -> None:
        dup = copy.deepcopy(CFPS[CFPS.index(next(c for c in CFPS if c["conf"]["name"] == "AI Context New York 2027"))])
        entries = CFPS + [dup]

        def fake_fetch(cache_dir, filename, url, offline=False):
            return entries if filename == "all-cfps.json" else EVENTS

        with mock.patch.object(pde, "fetch_json", side_effect=fake_fetch):
            cfps = pde._collect_cfps(CUTOFF, Path("unused"))
        self.assertEqual(
            len([cfp for cfp in cfps if cfp.name == "AI Context New York 2027"]),
            1,
        )

    def test_country_comes_from_location(self) -> None:
        self.assertEqual(self.by_name["DevFest 2026"].country, "Portugal")
        self.assertEqual(self.by_name["Dutch AI Conference"].country, "Netherlands")

    def test_topics_and_languages_from_event_tags(self) -> None:
        dutch = self.by_name["Dutch AI Conference"]
        self.assertEqual(dutch.topics, ("ai", "data", "ml"))
        self.assertEqual(dutch.languages, ("english",))
        self.assertIn(
            "containers",
            self.by_name["ContainerDays & AI Context London 2027"].topics,
        )

    def test_matched_event_url(self) -> None:
        # Real event hyperlinks, matched by (name, location, nearest date).
        self.assertTrue(self.by_name["Dutch AI Conference"].event_url.startswith("https://"))
        self.assertEqual(
            self.by_name["AI Context New York 2027"].cfp_url,
            "https://sessionize.com/ai-context-ny-co/",
        )

    def test_cfp_contains_typed_note_enrichment_fields(self) -> None:
        dutch = self.by_name["Dutch AI Conference"]
        self.assertEqual(dutch.source, "developers.events")
        self.assertEqual(dutch.event_date, datetime.date(2027, 3, 16))
        self.assertEqual(dutch.cfp_close, datetime.date(2026, 12, 18))
        self.assertEqual(dutch.location, "Amsterdam (Netherlands)")
        self.assertIsNone(dutch.event_date_text)
        self.assertIsNone(dutch.cfp_close_text)

    def test_event_url_falls_back_to_cfp_conf_when_matched_event_lacks_one(self) -> None:
        entry = copy.deepcopy(next(c for c in CFPS if c["link"] == "https://sessionize.com/dawn-conferences-2027/"))
        event = copy.deepcopy(next(
            e for e in EVENTS
            if e["name"] == "Dutch AI Conference" and e["date"] == entry["conf"]["date"]
        ))
        event.pop("hyperlink")

        cfp = pde._build_cfps([entry], [event], CUTOFF)[0]

        self.assertEqual(cfp.event_url, entry["conf"]["hyperlink"])
        self.assertEqual(cfp.topics, ("ai", "data", "ml"))


class TestSelectBestEvent(unittest.TestCase):
    def test_DevFest_picks_the_matching_city(self) -> None:
        candidates = [e for e in EVENTS if e["name"] == "DevFest 2026"]
        self.assertEqual(len(candidates), 4)  # Tripoli, Ismailia, Setif, Faro
        chosen = pde.select_best_event(candidates, "faro (portugal)", datetime.date(2026, 11, 6))
        self.assertTrue(chosen["location"].startswith("Faro"))

    def test_prefers_the_upcoming_edition(self) -> None:
        candidates = [e for e in EVENTS if e["name"] == "Dutch AI Conference"]
        self.assertEqual(len(candidates), 2)  # 2026-03 and 2027-03
        chosen = pde.select_best_event(candidates, "amsterdam (netherlands)", datetime.date(2026, 12, 18))
        self.assertEqual(pde.epoch_ms_to_date(chosen["date"][0]).year, 2027)


class TestHelpers(unittest.TestCase):
    def test_normalize_name(self) -> None:
        self.assertEqual(pde.normalize_name("AI Engineer World's Fair 2027!"), "aiengineerworldsfair2027")

    def test_extract_country_from_location(self) -> None:
        self.assertEqual(pde.extract_country_from_location("Faro (Portugal)"), "Portugal")
        self.assertEqual(pde.extract_country_from_location("Online"), "")
        self.assertEqual(pde.extract_country_from_location(None), "")

    def test_event_date_start(self) -> None:
        self.assertEqual(
            pde.event_date_start([1802908800000, 1802736000000]),
            datetime.date(2027, 2, 16),
        )
        self.assertIsNone(pde.event_date_start([]))

    def test_compute_cutoff_rolling_days(self) -> None:
        today = datetime.date(2026, 11, 2)
        self.assertEqual(pde.compute_cutoff(today, months_back=1), datetime.date(2026, 10, 3))
        self.assertEqual(pde.compute_cutoff(today, days_back=7), datetime.date(2026, 10, 26))

    def test_legacy_report_flags_remain_parseable(self) -> None:
        args = pde.build_arg_parser().parse_args([
            "--focus-tags", "ai", "--no-focus", "--no-frontmatter", "--no-backup"
        ])
        self.assertEqual(args.months_back, 1)


class TestDevelopersEventsSource(unittest.TestCase):
    def test_get_cfps_filters_typed_results_and_forwards_context(self) -> None:
        item = CFP(
            name="Dutch AI Conference",
            source="developers.events",
            event_date=datetime.date(2027, 3, 16),
            cfp_close=datetime.date(2026, 12, 18),
            location="Amsterdam (Netherlands)",
            country="Netherlands",
            topics=("ai", "data", "ml"),
            languages=("english",),
            event_url="https://dutchaiconference.com/",
            cfp_url="https://sessionize.com/dawn-conferences-2027/",
        )
        excluded = CFP(
            name="Excluded Conference",
            source="developers.events",
            topics=("excluded",),
        )
        context = SourceContext(
            cache=Path("cache/developers-events"),
            input_dir=Path("input"),
            offline=True,
        )
        filters = CFPFilters(
            as_of=TODAY,
            close_on_or_after=CUTOFF,
            excluded_topics=frozenset({"excluded"}),
            apply_source_filters=True,
        )
        source = pde.DevelopersEventsSource(context)

        with mock.patch.object(
            pde, "_collect_cfps", return_value=[item, excluded]
        ) as collect:
            cfps = source.get_cfps(filters)

        self.assertIs(source.context, context)
        collect.assert_called_once_with(
            CUTOFF, context.cache, True, apply_filters=True
        )
        self.assertEqual(cfps, [item])
        self.assertIsInstance(cfps[0], CFP)


if __name__ == "__main__":
    unittest.main(verbosity=2)
