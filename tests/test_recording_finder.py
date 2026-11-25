#!/usr/bin/env python3
"""Tests for the shared-CFP conference recording finder."""
from __future__ import annotations

import datetime
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "src" / "recording-finder"))

from agenda import AgendaEvent, MetadataStore, name_key, parse_agenda, url_key
from cfp import CFP
from discovery import Discovery, website_candidates, youtube_collection_url
from runner import discover_one, existing_recording_for_cfp, render_report, run, unique_conferences
from source_api import CFPCollection
from verify import YouTubeVerifier, resolve_recording_event


def make_cfp(**values) -> CFP:
    """Build typed test input while retaining unparseable source date text."""
    for key in ("event_date", "cfp_close"):
        value = values.get(key)
        if not isinstance(value, str):
            continue
        try:
            values[key] = datetime.date.fromisoformat(value)
        except ValueError:
            values[key] = None
            values[f"{key}_text"] = value
    values.setdefault("source", "manual")
    return CFP(**values)


class AgendaTest(unittest.TestCase):
    def test_markdown_and_metadata_keep_names_dates_and_attendees(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "README.md").write_text(
                "## 2026\n### April\n* 22-24: [Devoxx France 2026](https://devoxx.fr) - Paris (France)\n",
                encoding="utf-8",
            )
            metadata = root / "METADATA.csv"
            metadata.write_text(
                "event_id,attendees\n2026-04-22-Devoxx France 2026,attendees:4600\n",
                encoding="utf-8",
            )
            events = parse_agenda([root / "README.md"])
            self.assertEqual(events[0].event_id, "2026-04-22-Devoxx France 2026")
            store = MetadataStore(metadata)
            self.assertEqual(store.add_recording(events[0].event_id, "https://youtube.com/playlist?list=PL1"), "updated")
            store.save()
            text = metadata.read_text(encoding="utf-8")
            self.assertIn("attendees:4600,recording:https://youtube.com/playlist?list=PL1", text)
            second = MetadataStore(metadata)
            self.assertEqual(second.add_recording(events[0].event_id, "https://youtube.com/playlist?list=PL2"), "existing")
            self.assertNotIn("PL2", metadata.read_text(encoding="utf-8"))

    def test_comma_in_event_name_does_not_truncate_metadata_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "METADATA.csv"
            path.write_text("event_id,attendees\n2026-01-01-DevFest Troy, NY 2026,attendees:100\n", encoding="utf-8")
            store = MetadataStore(path)
            self.assertEqual(store.recording_for("2026-01-01-DevFest Troy, NY 2026"), "")
            store.add_recording("2026-01-01-DevFest Troy, NY 2026", "https://example.test/recordings")
            self.assertTrue(store.lines[1].startswith("2026-01-01-DevFest Troy, NY 2026,attendees:100,recording:"))

    def test_new_recording_only_row_and_idempotence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "METADATA.csv"
            path.write_text("event_id,attendees\n2026-01-01-Other,attendees:10\n", encoding="utf-8")
            store = MetadataStore(path)
            self.assertEqual(store.add_recording("2025-01-01-PyCon US 2025", "https://example.test/videos"), "created")
            store.save()
            original = path.read_text(encoding="utf-8")
            MetadataStore(path).save()
            self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_keys_keep_location_words_but_can_remove_edition_year(self) -> None:
        self.assertEqual(name_key("DevFest Faro 2026", include_year=False), "devfest faro")
        self.assertNotEqual(name_key("DevFest Faro 2026", include_year=False), name_key("DevFest Ismailia 2026", include_year=False))
        self.assertEqual(url_key("HTTPS://Example.com/events/?utm_source=x&a=1#top"), "example.com/events?a=1")


class DiscoveryTest(unittest.TestCase):
    def test_only_collections_are_youtube_candidates(self) -> None:
        playlist = "https://www.youtube.com/watch?v=abc&list=PL123"
        self.assertEqual(youtube_collection_url(playlist), "https://www.youtube.com/playlist?list=PL123")
        self.assertEqual(youtube_collection_url("https://www.youtube.com/watch?v=abc"), "")
        self.assertEqual(youtube_collection_url("https://www.youtube.com/@PyCon/videos"), "")

    def test_official_site_links_playlist_but_not_bare_channel(self) -> None:
        html = """
          <a href="https://www.youtube.com/playlist?list=PL2025">2025 talks</a>
          <a href="https://www.youtube.com/@example/videos">Videos</a>
          <a href="https://vimeo.com/example">Conference recordings</a>
        """
        found = website_candidates("https://event.test/2026", html)
        urls = {item["url"] for item in found}
        self.assertIn("https://www.youtube.com/playlist?list=PL2025", urls)
        self.assertIn("https://vimeo.com/example", urls)
        self.assertNotIn("https://www.youtube.com/@example/videos", urls)

    def test_playlist_search_does_not_auto_verify_ownership(self) -> None:
        discovery = Discovery(Path("unused"), runner=lambda query: ([{
            "title": "ExampleConf 2025 recordings",
            "url": "https://www.youtube.com/playlist?list=PL1",
            "channel": "ExampleConf",
        }], ""))
        with tempfile.TemporaryDirectory() as tmp:
            discovery.cache_dir = Path(tmp)
            found, issues = discovery.youtube("ExampleConf 2026", 2025, max_editions=1)
        self.assertEqual(issues, [])
        self.assertEqual(found[0]["confidence"], "needs-verification")

    def test_youtube_access_errors_open_circuit_without_more_calls(self) -> None:
        calls = []

        def fail(query):
            calls.append(query)
            return [], "Sign in to confirm you are not a bot"

        with tempfile.TemporaryDirectory() as tmp:
            discovery = Discovery(Path(tmp), runner=fail, delay=0)
            for _index in range(3):
                discovery.youtube("Example 2026", 2025, max_editions=1)
            _found, issues = discovery.youtube("Another 2026", 2025, max_editions=1)
        self.assertEqual(len(calls), 1)  # Repeated queries reuse the cached error.
        self.assertIn("stopped", issues[0])


class VerificationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.agenda = [
            AgendaEvent("2025-05-14-PyConUS 2025", "PyConUS 2025", "2025-05-14", "https://us.pycon.org/2025/", "Pittsburgh, PA (USA)"),
            AgendaEvent("2026-05-13-PyConUS 2026", "PyConUS 2026", "2026-05-13", "https://us.pycon.org/2026/", "Pittsburgh, PA (USA)"),
        ]
        self.cfp = make_cfp(
            name="PyConUS 2026",
            event_date="2026-05-13",
            location="Pittsburgh, PA (USA)",
            country="USA",
        )

    def verifier(self) -> YouTubeVerifier:
        return YouTubeVerifier(Path("unused"))

    def candidate(self) -> dict:
        return {
            "url": "https://www.youtube.com/playlist?list=PL1",
            "kind": "youtube-playlist",
            "provider": "event-website",
            "confidence": "official-link",
            "edition_year": 2025,
            "evidence": "Official site links the collection.",
        }

    def test_earlier_edition_updates_actual_recording_event(self) -> None:
        verifier = self.verifier()
        with mock.patch.object(verifier, "_extract", return_value=({
            "title": "PyConUS 2025", "channel": "Python Software Foundation",
            "entries": [{"title": "Opening keynote"}],
        }, "live")), mock.patch.object(verifier, "_feed", return_value=(
            [datetime.date(2025, 6, 1)], ["Opening keynote"], ""
        )):
            verified, reason = verifier.verify(self.candidate(), self.cfp, self.agenda)
            reverified, reverify_reason = verifier.verify(verified, self.cfp, self.agenda)
        self.assertEqual(reason, "verified")
        self.assertEqual(reverify_reason, "verified")
        self.assertEqual(reverified["evidence"].count("Playlist metadata confirms"), 1)
        self.assertEqual(verified["event_id"], "2025-05-14-PyConUS 2025")
        self.assertEqual(verified["edition_relation"], "earlier")
        self.assertEqual(verified["latest_publication_date"], "2025-06-01")

    def test_search_result_requires_human_ownership_review(self) -> None:
        candidate = {**self.candidate(), "provider": "youtube-search", "confidence": "needs-verification"}
        verified, reason = self.verifier().verify(candidate, self.cfp, self.agenda)
        self.assertIsNone(verified)
        self.assertIn("manual review", reason)

    def test_prior_edition_channel_can_verify_new_playlist_ownership(self) -> None:
        older = AgendaEvent("2024-05-01-PyConUS 2024", "PyConUS 2024", "2024-05-01", "https://us.pycon.org/2024/", "Pittsburgh, PA (USA)")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "METADATA.csv"
            path.write_text(
                "event_id,attendees\n2024-05-01-PyConUS 2024,recording:https://www.youtube.com/playlist?list=OLD\n",
                encoding="utf-8",
            )
            store = MetadataStore(path)
            candidate = {**self.candidate(), "provider": "youtube-search", "channel_id": "UC1"}
            verifier = self.verifier()

            def extract(url):
                if "list=OLD" in url:
                    return {"title": "PyConUS 2024", "channel_id": "UC1"}, "live"
                return {
                    "title": "PyConUS 2025", "channel_id": "UC1",
                    "entries": [{"title": "Opening keynote"}],
                }, "live"

            with mock.patch.object(verifier, "_extract", side_effect=extract), mock.patch.object(
                verifier, "_feed", return_value=([datetime.date(2025, 6, 1)], ["Opening keynote"], "")
            ):
                verified, reason = verifier.verify(
                    candidate, self.cfp, [*self.agenda, older], store=store
                )
        self.assertEqual(reason, "verified")
        self.assertIn("metadata", verified["evidence"])

    def test_later_recording_edition_is_rejected(self) -> None:
        verifier = self.verifier()
        with mock.patch.object(verifier, "_extract", return_value=({
            "title": "PyConUS 2026", "entries": [{"title": "A talk"}],
        }, "live")):
            verified, reason = verifier.verify(
                {**self.candidate(), "edition_year": 2026},
                make_cfp(name="PyConUS 2025", event_date="2025-05-14"),
                self.agenda,
            )
        self.assertIsNone(verified)
        self.assertIn("later", reason)

    def test_region_conflict_is_rejected(self) -> None:
        event = AgendaEvent(
            "2024-03-19-Cloud Native StartupFest Europe", "Cloud Native StartupFest Europe",
            "2024-03-19", "https://example.test", "Paris (France)",
        )
        verifier = self.verifier()
        with mock.patch.object(verifier, "_extract", return_value=({
            "title": "Cloud Native StartupFest NA 2024", "entries": [{"title": "A talk"}],
        }, "live")):
            verified, reason = verifier.verify(
                {**self.candidate(), "edition_year": 2024},
                make_cfp(name="Cloud Native StartupFest Europe", event_date="2024-03-19"),
                [event],
            )
        self.assertIsNone(verified)
        self.assertIn("region", reason)

    def test_stale_playlist_is_not_added(self) -> None:
        verifier = self.verifier()
        with mock.patch.object(verifier, "_extract", return_value=({
            "title": "PyConUS 2025", "entries": [{"title": "A talk"}],
        }, "live")), mock.patch.object(verifier, "_feed", return_value=(
            [datetime.date(2025, 5, 1)], ["A talk"], ""
        )):
            verified, reason = verifier.verify(self.candidate(), self.cfp, self.agenda)
        self.assertIsNone(verified)
        self.assertIn("date is unverified", reason)

    def test_ambiguous_recording_edition_is_rejected(self) -> None:
        events = [
            AgendaEvent("2025-01-01-DevFest 2025", "DevFest 2025", "2025-01-01", "https://one.test", "Faro (Portugal)"),
            AgendaEvent("2025-01-01-DevFest 2025", "DevFest 2025", "2025-01-01", "https://two.test", "Faro (Portugal)"),
        ]
        cfp = make_cfp(name="DevFest 2026", location="Faro (Portugal)", country="Portugal")
        event, reason = resolve_recording_event(cfp, 2025, events)
        self.assertIsNone(event)
        self.assertIn("ambiguous", reason)

    def test_location_resolves_same_day_series_editions(self) -> None:
        events = [
            AgendaEvent("2025-01-01-DevFest Faro 2025", "DevFest Faro 2025", "2025-01-01", "https://one.test", "Faro (Portugal)"),
            AgendaEvent("2025-01-01-DevFest Ismailia 2025", "DevFest Ismailia 2025", "2025-01-01", "https://two.test", "Ismailia (Egypt)"),
        ]
        cfp = make_cfp(name="DevFest Ismailia 2026", event_date="2026-01-01", location="Ismailia (Egypt)")
        event, _reason = resolve_recording_event(cfp, 2025, events)
        self.assertEqual(event.event_id, "2025-01-01-DevFest Ismailia 2025")


class ExistingRecordingScopeTest(unittest.TestCase):
    def test_prior_series_recording_prevents_any_new_research(self) -> None:
        event = AgendaEvent(
            "2025-05-14-PyConUS 2025", "PyConUS 2025", "2025-05-14",
            "https://us.pycon.org/2025/", "Pittsburgh (USA)",
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "METADATA.csv"
            path.write_text(
                "event_id,attendees\n2025-05-14-PyConUS 2025,recording:https://example.test/pycon\n",
                encoding="utf-8",
            )
            store = MetadataStore(path)
            cfp = make_cfp(
                name="PyConUS 2026", event_date="2026-05-13",
                event_url="https://us.pycon.org/2026/", location="Long Beach (USA)",
            )
            discovery = mock.Mock()
            result = discover_one(cfp, discovery, mock.Mock(), [event], store, {}, 1)
        self.assertEqual(result["status"], "already_recorded")
        self.assertEqual(result["recording"], "https://example.test/pycon")
        discovery.website.assert_not_called()
        discovery.youtube.assert_not_called()

    def test_shared_city_series_does_not_use_another_city_recording(self) -> None:
        events = [
            AgendaEvent("2025-01-01-DevFest 2025", "DevFest 2025", "2025-01-01", "https://faro.test", "Faro (Portugal)"),
            AgendaEvent("2025-02-01-DevFest 2025", "DevFest 2025", "2025-02-01", "https://ismailia.test", "Ismailia (Egypt)"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "METADATA.csv"
            path.write_text(
                "event_id,attendees\n2025-01-01-DevFest 2025,recording:https://example.test/faro\n",
                encoding="utf-8",
            )
            store = MetadataStore(path)
            cfp = make_cfp(name="DevFest 2026", location="Ismailia (Egypt)")
            associated = existing_recording_for_cfp(cfp, events, store)
        self.assertIsNone(associated)


class DeduplicationTest(unittest.TestCase):
    def test_source_priority_deduplicates_exact_edition_not_series(self) -> None:
        collection = CFPCollection({
            "open-tech-cfps": [make_cfp(name="Example 2026", event_date="2026-01-01", location="Online", source="open-tech-cfps")],
            "manual": [make_cfp(name="Example 2026", event_date="2026-01-01", location="Online", source="manual")],
            "developers.events": [make_cfp(name="Example 2025", event_date="2025-01-01", location="Online", source="developers.events")],
        }, {})
        cfps = unique_conferences(collection)
        self.assertEqual(len(cfps), 2)
        current = next(cfp for cfp in cfps if cfp.event_date_value == "2026-01-01")
        self.assertEqual(current.source, "manual")


class AcademicRoundDeduplicationTest(unittest.TestCase):
    def test_cfp_rounds_share_one_recording_search_identity(self) -> None:
        cfps = [
            make_cfp(
                name=f"ICDCS 2020 ({stage})",
                event_date="2020-07-08",
                cfp_close="2019-12-01" if stage == "abstract" else "2020-01-01",
                location="Singapore",
                cfp_url=f"https://example.test/{stage}",
                source="ccf-deadlines",
            )
            for stage in ("abstract", "submission", "decision")
        ]
        collection = CFPCollection({"ccf-deadlines": cfps}, {})
        conferences = unique_conferences(collection)
        self.assertEqual(len(conferences), 1)
        self.assertEqual(conferences[0].name, "ICDCS 2020")
        self.assertEqual(len(conferences[0].metadata["cfp_round_names"]), 3)


class ReportTest(unittest.TestCase):
    def test_report_separates_new_and_existing_recordings(self) -> None:
        results = [
            {
                "status": "added",
                "source_row": {"name": "New Conf 2025"},
                "recording": {
                    "url": "https://example.test/new", "recording_event_name": "New Conf 2025",
                    "recording_event_date": "2025-01-01", "evidence": "Verified ownership and dates.",
                },
            },
            {
                "status": "already_recorded", "event_id": "2024-01-01-Existing Conf 2024",
                "source_row": {"name": "Existing Conf 2024"},
                "recording": "https://example.test/existing",
            },
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.md"
            render_report(path, results, CFPCollection({"manual": []}, {}), True)
            report = path.read_text(encoding="utf-8")
        self.assertIn("## New discoveries", report)
        self.assertIn("## Conferences with recordings already present", report)
        self.assertIn("[Open recording](https://example.test/new)", report)
        self.assertIn("[Open recording](https://example.test/existing)", report)
        self.assertIn("New verified recording discoveries: 1", report)
        self.assertIn("Conferences with recordings already present: 1", report)


class EndToEndTest(unittest.TestCase):
    def test_verified_discovery_updates_metadata_and_writes_reports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            agenda = root / "agenda"
            agenda.mkdir()
            (agenda / "README.md").write_text(
                "## 2025\n### May\n* 14-22: [PyConUS 2025](https://us.pycon.org/2025/) - Pittsburgh (USA)\n",
                encoding="utf-8",
            )
            (agenda / "archives").mkdir()
            (agenda / "METADATA.csv").write_text(
                "event_id,attendees\n2025-05-14-PyConUS 2025,attendees:2500\n",
                encoding="utf-8",
            )
            cfp = make_cfp(
                name="PyConUS 2025", event_date="2025-05-14",
                cfp_close="2024-12-01", cfp_url="https://example.test/cfp",
                event_url="https://us.pycon.org/2025/", location="Pittsburgh (USA)",
                source="developers.events",
            )
            collection = CFPCollection({"developers.events": [cfp]}, {})
            candidate = {
                "url": "https://www.youtube.com/playlist?list=PL1",
                "kind": "youtube-playlist", "provider": "event-website",
                "evidence": "Official event-site link.",
            }
            verified = {
                **candidate, "confidence": "verified", "edition_year": 2025,
                "event_id": "2025-05-14-PyConUS 2025", "recording_event_name": "PyConUS 2025",
                "recording_event_date": "2025-05-14", "edition_relation": "same",
            }
            output = root / "reports" / "recordings"
            args = SimpleNamespace(
                today="2026-11-21", cache=str(root / "cache"), input=str(root / "input"),
                agenda_repo=str(agenda), source=["developers.events"], max_events=0,
                approvals=None, offline=False, delay=0, workers=1, yt_dlp="yt-dlp",
                first_year=1900, max_editions=1, dry_run=False, output=str(output),
            )
            discovery = mock.Mock()
            discovery.today = datetime.date(2026, 11, 21)
            discovery.website.return_value = ([candidate], "live")
            with mock.patch("runner.get_cfps", return_value=collection), mock.patch(
                "runner.Discovery", return_value=discovery
            ), mock.patch("runner.YouTubeVerifier") as verifier_class:
                verifier_class.return_value.verify.return_value = (verified, "verified")
                status = run(args)
            self.assertEqual(status, 0)
            metadata = (agenda / "METADATA.csv").read_text(encoding="utf-8")
            self.assertIn("attendees:2500,recording:https://www.youtube.com/playlist?list=PL1", metadata)
            self.assertIn("New verified recording discoveries: 1", output.with_suffix(".md").read_text(encoding="utf-8"))
            report = json.loads(output.with_suffix(".json").read_text(encoding="utf-8"))
            self.assertEqual(report["results"][0]["status"], "added")
            self.assertEqual(
                report["results"][0]["source_row"]["event_date"], "2025-05-14"
            )
            self.assertEqual(
                report["results"][0]["source_row"]["source"], "developers.events"
            )
            self.assertEqual(report["collection_errors"], {})
            self.assertFalse((root / "data").exists())

    def test_partial_collection_returns_nonzero_and_labels_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            agenda = root / "agenda"
            (agenda / "archives").mkdir(parents=True)
            (agenda / "README.md").write_text("", encoding="utf-8")
            metadata = agenda / "METADATA.csv"
            metadata.write_text("event_id,attendees\n", encoding="utf-8")
            output = root / "report"
            args = SimpleNamespace(
                today="2026-11-21", cache=str(root / "cache"), input=str(root / "input"),
                agenda_repo=str(agenda), source=["developers.events"], max_events=0,
                approvals=None, offline=False, delay=0, workers=1, yt_dlp="skip",
                first_year=1900, max_editions=1, dry_run=False, output=str(output),
            )
            collection = CFPCollection(
                {"developers.events": []}, {"developers.events": RuntimeError("offline")}
            )
            with mock.patch("runner.get_cfps", return_value=collection):
                status = run(args)
            self.assertEqual(status, 1)
            self.assertIn("partial", output.with_suffix(".md").read_text(encoding="utf-8"))
            report = json.loads(output.with_suffix(".json").read_text(encoding="utf-8"))
            self.assertEqual(report["collection_errors"], {"developers.events": "offline"})
            self.assertEqual(metadata.read_text(encoding="utf-8"), "event_id,attendees\n")


if __name__ == "__main__":
    unittest.main(verbosity=2)
