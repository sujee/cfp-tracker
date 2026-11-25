#!/usr/bin/env python3
"""Offline tests for src/process-open-tech-cfps.py using real source slices."""
from __future__ import annotations

import copy
import datetime
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "open-tech-cfps"
sys.path.insert(0, str(ROOT / "src"))

import config
from cfp import CFP, CFPFilters
from source_api import SourceContext
import cfp_writer as cw


def load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


potc = load_module(ROOT / "src" / "process-open-tech-cfps.py", "potc")
OPEN = json.loads((FIX / "open.sample.json").read_text(encoding="utf-8"))
CLOSED = json.loads((FIX / "closed.sample.json").read_text(encoding="utf-8"))
CUTOFF = datetime.date(2026, 10, 13)


class OpenTechTestCase(unittest.TestCase):
    def setUp(self) -> None:
        # Fixture coverage must not depend on a developer's personal filters.
        ignore_patch = mock.patch.object(config, "IGNORE_TOPICS", [])
        ignore_patch.start()
        self.addCleanup(ignore_patch.stop)

    def collect(self, open_data=None, closed_data=None, cutoff=CUTOFF, apply_filters=True):
        open_data = OPEN if open_data is None else open_data
        closed_data = CLOSED if closed_data is None else closed_data

        def fake_fetch(url, cache_path=None, cache_key=None, offline=False):
            if url.endswith("/open.json"):
                return copy.deepcopy(open_data)
            if url.endswith("/closed.json"):
                return copy.deepcopy(closed_data)
            raise AssertionError(f"unexpected URL: {url}")

        with mock.patch.object(potc, "_fetch_json", side_effect=fake_fetch):
            return potc._collect_cfps(cutoff, apply_filters=apply_filters)


class TestFetchCache(OpenTechTestCase):
    def test_online_fetch_refreshes_an_existing_cache_atomically(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            dest = cache / "feed.json"
            dest.write_text('{"cfps": []}', encoding="utf-8")
            response = io.BytesIO(b'{"cfps": [{"name": "Live"}]}')
            with mock.patch("http_cache.urllib.request.urlopen", return_value=response) as fetch:
                result = potc._fetch_json("https://example.test", cache, "feed.json")
            self.assertEqual(result, {"cfps": [{"name": "Live"}]})
            self.assertEqual(
                json.loads(dest.read_text(encoding="utf-8")),
                {"cfps": [{"name": "Live"}]},
            )
            self.assertEqual(list(cache.glob("*.tmp")), [])
            fetch.assert_called_once()

    def test_fetch_error_uses_and_reports_valid_cached_fallback(self) -> None:
        cached = {"cfps": [{"name": "Cached"}]}
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            (cache / "feed.json").write_text(json.dumps(cached), encoding="utf-8")
            with (
                mock.patch("http_cache.urllib.request.urlopen", side_effect=OSError("down")),
                redirect_stderr(io.StringIO()) as errors,
            ):
                result = potc._fetch_json("https://example.test", cache, "feed.json")
            self.assertEqual(result, cached)
            self.assertIn("cache fallback", errors.getvalue())

    def test_schema_invalid_live_feed_preserves_the_old_good_cache(self) -> None:
        cached = {"cfps": [{"name": "Cached"}]}
        cached_text = json.dumps(cached, indent=2)
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            dest = cache / "feed.json"
            dest.write_text(cached_text, encoding="utf-8")
            response = io.BytesIO(b'{"message": "temporarily unavailable"}')
            with (
                mock.patch("http_cache.urllib.request.urlopen", return_value=response),
                redirect_stderr(io.StringIO()),
            ):
                result = potc._fetch_json("https://example.test/feed.json", cache, "feed.json")
            self.assertEqual(result, cached)
            self.assertEqual(dest.read_text(encoding="utf-8"), cached_text)

            with mock.patch("http_cache.urllib.request.urlopen") as fetch:
                offline_result = potc._fetch_json(
                    "https://example.test/feed.json", cache, "feed.json", offline=True
                )
            self.assertEqual(offline_result, cached)
            fetch.assert_not_called()

    def test_offline_rejects_a_schema_invalid_cached_feed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            dest = cache / "feed.json"
            dest.write_text('{"message": "temporarily unavailable"}', encoding="utf-8")
            with mock.patch("http_cache.urllib.request.urlopen") as fetch:
                with self.assertRaisesRegex(ValueError, "cfps list"):
                    potc._fetch_json(
                        "https://example.test/feed.json", cache, "feed.json", offline=True
                    )
            self.assertEqual(dest.read_text(encoding="utf-8"), '{"message": "temporarily unavailable"}')
            fetch.assert_not_called()

    def test_offline_reads_cache_without_touching_the_network(self) -> None:
        cached = {"cfps": [{"name": "Cached"}]}
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            (cache / "feed.json").write_text(json.dumps(cached), encoding="utf-8")
            with mock.patch("http_cache.urllib.request.urlopen") as fetch:
                result = potc._fetch_json(
                    "https://example.test", cache, "feed.json", offline=True
                )
            self.assertEqual(result, cached)
            fetch.assert_not_called()

    def test_malformed_cache_is_not_a_silent_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            (cache / "feed.json").write_text("not json", encoding="utf-8")
            with mock.patch("http_cache.urllib.request.urlopen", side_effect=OSError("down")):
                with self.assertRaisesRegex(ValueError, "cache fallback is unavailable"):
                    potc._fetch_json("https://example.test", cache, "feed.json")


class TestDatesAndBenefits(OpenTechTestCase):
    def test_parses_utc_and_other_aware_offsets(self) -> None:
        self.assertEqual(
            potc._parse_utc("2026-11-12T04:59:00Z"),
            datetime.datetime(2026, 11, 12, 4, 59, tzinfo=datetime.timezone.utc),
        )
        self.assertEqual(
            potc._parse_utc("2026-11-12T05:59:00+01:00"),
            datetime.datetime(2026, 11, 12, 4, 59, tzinfo=datetime.timezone.utc),
        )

    def test_rejects_missing_naive_and_invalid_datetimes(self) -> None:
        for value in (None, "", "2026-11-12", "2026-11-12T04:59:00", "not-a-date"):
            with self.subTest(value=value):
                self.assertIsNone(potc._parse_utc(value))

    def test_event_dates_are_strict_iso_dates(self) -> None:
        self.assertEqual(potc._parse_date("2027-07-01"), datetime.date(2027, 7, 1))
        for value in (None, "", "2027-07-01junk", "July 2027"):
            with self.subTest(value=value):
                self.assertIsNone(potc._parse_date(value))

    def test_maps_only_explicit_travel_and_accommodation_coverage(self) -> None:
        event = {
            "perks": {
                "travel": "expenses covered",
                "accommodation": "Expenses Covered",
                "fee": "free for speakers",
            }
        }
        self.assertEqual(potc.benefits_of(event), ("travel", "hotel"))
        self.assertEqual(potc.benefits_of({"perks": {"fee": "free for speakers"}}), ())
        self.assertEqual(potc.benefits_of({"perks": {"travel": "not covered"}}), ())
        self.assertEqual(potc.benefits_of({"perks": None}), ())


class TestCollectCfps(OpenTechTestCase):
    def test_real_fixtures_filter_sort_and_map_fields(self) -> None:
        cfps = self.collect()
        self.assertEqual(
            [cfp.name for cfp in cfps],
            [
                "6th Annual North Carolina Cybersecurity Symposium",
                "Atlanta Hardware Builders",
                "PASSMN Monthly Meetings 2026",
                "Agile On The Beach 2027",
            ],
        )
        self.assertNotIn("VKU-Gipfel 2027", {cfp.name for cfp in cfps})

        atlanta = cfps[1]
        self.assertEqual(atlanta.event_date, datetime.date(2026, 12, 3))
        self.assertEqual(atlanta.country, "USA")
        self.assertEqual(atlanta.cfp_close, datetime.date(2026, 11, 12))
        self.assertEqual(
            atlanta.cfp_url, "https://sessionize.com/atlanta-hardware-builders/"
        )

        online = cfps[2]
        self.assertIsNone(online.event_date)
        self.assertEqual(online.event_date_value, "TBA")
        self.assertEqual(online.location, "Online")
        self.assertEqual(online.country, "Online")
        self.assertEqual(online.topics, ("azure", "data", "microsoft"))

        agile = cfps[3]
        self.assertEqual(agile.country, "UK")
        self.assertEqual(agile.benefits, ("travel", "hotel"))
        self.assertEqual(agile.cfp_close, datetime.date(2026, 11, 15))

        recently_closed = cfps[0]
        self.assertIsNone(recently_closed.event_url)
        self.assertEqual(recently_closed.benefits, ())  # a waived fee is not an honorarium

    def test_cutoff_includes_the_whole_cutoff_utc_date(self) -> None:
        cfps = self.collect(cutoff=datetime.date(2026, 11, 12))
        names = {cfp.name for cfp in cfps}
        self.assertIn("Atlanta Hardware Builders", names)
        self.assertNotIn("6th Annual North Carolina Cybersecurity Symposium", names)

    def test_duplicate_open_and_closed_record_imports_once(self) -> None:
        closed = copy.deepcopy(CLOSED)
        closed["cfps"].append(copy.deepcopy(OPEN["cfps"][0]))
        cfps = self.collect(closed_data=closed)
        self.assertEqual(len(cfps), 4)
        self.assertEqual(
            sum(cfp.name == "Atlanta Hardware Builders" for cfp in cfps), 1
        )

    def test_same_name_and_deadline_uses_the_newest_record(self) -> None:
        opened = copy.deepcopy(OPEN)
        other = copy.deepcopy(opened["cfps"][0])
        other["id"] = "sessionize:atlanta-hardware-builders-another-edition"
        other["url"] = "https://sessionize.com/atlanta-hardware-builders-another-edition/"
        other["updated"] = "2026-11-11T00:00:00Z"
        opened["cfps"].append(other)
        cfps = self.collect(open_data=opened)
        atlanta = [cfp for cfp in cfps if cfp.name == "Atlanta Hardware Builders"]
        self.assertEqual(len(atlanta), 1)
        self.assertEqual(atlanta[0].cfp_url, other["url"])

    def test_requires_name_and_cfp_url(self) -> None:
        opened = copy.deepcopy(OPEN)
        opened["cfps"][0]["url"] = ""
        opened["cfps"][1]["name"] = "  "
        cfps = self.collect(open_data=opened)
        self.assertEqual({cfp.name for cfp in cfps[1:]}, {"Agile On The Beach 2027"})
        self.assertEqual(len(cfps), 2)

    def test_ignore_topics_checks_names_and_tags(self) -> None:
        with mock.patch.object(config, "IGNORE_TOPICS", ["agile", "azure"]):
            cfps = self.collect()
        self.assertNotIn("Agile On The Beach 2027", {cfp.name for cfp in cfps})
        self.assertNotIn("PASSMN Monthly Meetings 2026", {cfp.name for cfp in cfps})
        self.assertEqual(len(cfps), 2)

    def test_collection_can_bypass_configured_topic_filters(self) -> None:
        with mock.patch.object(config, "IGNORE_TOPICS", ["agile", "azure"]):
            cfps = self.collect(apply_filters=False)
        names = {cfp.name for cfp in cfps}
        self.assertIn("Agile On The Beach 2027", names)
        self.assertIn("PASSMN Monthly Meetings 2026", names)
        self.assertIn("VKU-Gipfel 2027", names)
        self.assertEqual(len(cfps), 5)

    def test_malformed_feed_fails_instead_of_silently_importing_nothing(self) -> None:
        with self.assertRaisesRegex(ValueError, "cfps list"):
            self.collect(open_data=[])


class TestOpenTechCfpsSource(unittest.TestCase):
    def setUp(self) -> None:
        self.today = datetime.date(2026, 11, 12)
        self.context = SourceContext(
            cache=Path("cache"), input_dir=Path("input"), offline=True
        )
        self.source = potc.OpenTechCfpsSource(self.context)

    def test_get_cfps_forwards_arguments_and_returns_typed_results(self) -> None:
        filters = CFPFilters(
            as_of=self.today,
            close_on_or_after=CUTOFF,
            excluded_topics=frozenset({"excluded"}),
            apply_source_filters=True,
        )
        cfps = [
            CFP(
                name="Typed Conference",
                source="open-tech-cfps",
                event_date=datetime.date(2027, 1, 10),
                cfp_close=datetime.date(2026, 12, 1),
                cfp_url="https://example.test/cfp",
            ),
            CFP(name="Excluded Conference", source="open-tech-cfps"),
        ]
        with mock.patch.object(potc, "_collect_cfps", return_value=cfps) as collect:
            result = self.source.get_cfps(filters)

        self.assertIs(self.source.context, self.context)
        collect.assert_called_once_with(
            CUTOFF,
            self.context.cache,
            offline=True,
            apply_filters=True,
        )
        self.assertEqual(result, [cfps[0]])
        self.assertEqual(result[0].cfp_close, datetime.date(2026, 12, 1))

    def test_get_cfps_defaults_to_the_minimum_cutoff(self) -> None:
        filters = CFPFilters(as_of=self.today)
        with mock.patch.object(potc, "_collect_cfps", return_value=[]) as collect:
            self.assertEqual(self.source.get_cfps(filters), [])

        collect.assert_called_once_with(
            datetime.date.min,
            self.context.cache,
            offline=True,
            apply_filters=False,
        )


class TestMain(OpenTechTestCase):
    def test_writes_notes_source_and_manifest(self) -> None:
        def fake_fetch(url, cache_path=None, cache_key=None, offline=False):
            return copy.deepcopy(OPEN if url.endswith("/open.json") else CLOSED)

        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            manifest = Path(tmp) / "manifest.json"
            argv = [
                "process-open-tech-cfps.py",
                "--out", str(data_dir),
                "--today", "2026-11-12",
                "--manifest", str(manifest),
            ]
            cw.reset_cfp_url_index()
            with (
                mock.patch.object(potc, "_fetch_json", side_effect=fake_fetch),
                mock.patch.object(sys, "argv", argv),
                redirect_stdout(io.StringIO()) as output,
            ):
                self.assertEqual(potc.main(), 0)

            notes = list(data_dir.rglob("*.md"))
            self.assertEqual(len(notes), 4)
            self.assertEqual(len(json.loads(manifest.read_text(encoding="utf-8"))), 4)
            self.assertIn(
                "open-tech-cfps: found 4 (new 4, updated 0, unchanged 0)",
                output.getvalue(),
            )
            for note in notes:
                frontmatter, _ = cw._read_frontmatter(note)
                self.assertEqual(frontmatter["source"], "open-tech-cfps")
                self.assertTrue(frontmatter["event_type"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
