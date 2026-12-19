#!/usr/bin/env python3
"""Tests for src/cfp_writer.py — change detection and field preservation.

Run from the project folder:

    python3 -m unittest discover -s tests -v

These cover the contract that a refresh only rewrites a note when the
source-derived frontmatter properties actually change, and that user-owned
content (body notes, ``priority``/``status``/``submissions``, extra frontmatter) survives.
Topics and languages are cumulative: existing values survive and new source
values append.
"""
from __future__ import annotations

import contextlib
import datetime
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import cfp_writer as cw  # noqa: E402
import config  # noqa: E402
from cfp import CFP  # noqa: E402


def sample_cfp(**overrides) -> CFP:
    values = {
        "name": "Power Platform Days Barcelona 2026",
        "event_date": datetime.date(2026, 12, 19),
        "location": "Online",
        "country": "Online",
        "cfp_close": datetime.date(2026, 11, 30),
        "topics": ("microsoft", "cloud", "automation"),
        "event_url": "https://powerplatform.com",
        "cfp_url": "https://sessionize.com/power-platform-days-barcelona-2026/",
        "source": "developers.events",
    }
    values.update(overrides)
    for field in ("topics", "languages", "benefits"):
        values[field] = tuple(values.get(field, ()))
    return CFP(**values)


class WriterTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data = Path(self._tmp.name)
        cw.reset_cfp_url_index()  # each test is a fresh data dir
        self.row = sample_cfp()
        self.path = (
            self.data / "2026" / "2026-11-30_power-platform-days-barcelona-2026.md"
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # -- helpers ----------------------------------------------------------
    def write_initial(self) -> str:
        status = cw.upsert(self.data, self.row)
        self.assertEqual(status, "new")
        return self.path.read_text(encoding="utf-8")

    def edit(self, old: str, new: str) -> None:
        text = self.path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        self.path.write_text(text.replace(old, new, 1), encoding="utf-8")

    def frontmatter(self) -> dict:
        """Parsed frontmatter (typed values, straight from the YAML reader)."""
        fm, _ = cw._read_frontmatter(self.path)
        return fm


class TestTypedCfpApi(WriterTestCase):
    def test_source_facing_apis_reject_legacy_row_dicts(self) -> None:
        legacy = {"name": "Legacy Conference", "source": "manual"}
        calls = (
            lambda: cw.note_path(self.data, legacy),
            lambda: cw.upsert(self.data, legacy),
            lambda: cw.upsert_counted(self.data, legacy, {}, []),
            lambda: cw.emit_cfps(self.data, [legacy]),
        )
        for call in calls:
            with self.subTest(call=call):
                with self.assertRaises(TypeError):
                    call()

    def test_note_dict_uses_typed_values_and_metadata(self) -> None:
        cfp = sample_cfp(
            name="Unscheduled Conference",
            event_date=None,
            event_date_text="TBA",
            cfp_close=None,
            cfp_close_text="Unstated",
            metadata={"_legacy_event_year": "2027", "closed": True},
        )

        row = cw._note_dict(cfp)

        self.assertEqual(row["event_date"], "TBA")
        self.assertEqual(row["cfp_close"], "Unstated")
        self.assertEqual(row["topics"], list(cfp.topics))
        self.assertEqual(row["_legacy_event_year"], "2027")
        self.assertIs(row["closed"], True)
        self.assertEqual(
            cw.note_path(self.data, cfp),
            self.data / "2027" / "2027_unscheduled-conference.md",
        )

    def test_emit_cfps_groups_typed_objects_by_source(self) -> None:
        other = sample_cfp(
            name="Another Conference",
            source="confs.tech",
            cfp_url="https://example.com/another-cfp",
        )
        result = mock.Mock(
            summaries={
                "developers.events": {
                    "found": 1,
                    "new": 1,
                    "updated": 0,
                    "unchanged": 0,
                    "skipped": 0,
                },
                "confs.tech": {
                    "found": 1,
                    "new": 0,
                    "updated": 1,
                    "unchanged": 0,
                    "skipped": 0,
                },
            },
            produced=set(),
            superseded=set(),
        )
        with mock.patch("reconcile.reconcile_cfps", return_value=result) as reconcile:
            counts = cw.emit_cfps(self.data, [self.row, other], today="2026-11-06")

        args, kwargs = reconcile.call_args
        self.assertEqual(args[0], self.data)
        self.assertEqual(
            args[1],
            {"developers.events": [self.row], "confs.tech": [other]},
        )
        self.assertIs(args[1]["developers.events"][0], self.row)
        self.assertIs(args[1]["confs.tech"][0], other)
        self.assertEqual(kwargs["today"], "2026-11-06")
        self.assertEqual(
            counts,
            {"found": 2, "new": 1, "updated": 1, "unchanged": 0, "skipped": 0},
        )


class TestNewAndUnchanged(WriterTestCase):
    def test_first_write_is_new_and_creates_year_folder(self) -> None:
        status = cw.upsert(self.data, self.row)
        self.assertEqual(status, "new")
        self.assertTrue(self.path.is_file())
        self.assertEqual(self.path.parent.name, "2026")

    def test_new_note_defaults_to_unassigned_and_new(self) -> None:
        self.write_initial()

        fm = self.frontmatter()
        self.assertEqual(fm["priority"], "Unassigned")
        self.assertEqual(fm["status"], "new")
        text = self.path.read_text(encoding="utf-8")
        self.assertIn("\npriority: Unassigned\n", text)
        self.assertIn("\nstatus: new\n", text)
        self.assertNotIn("shortlist", text)
        self.assertNotIn("dismissed", text)

    def test_refresh_backfills_research_state_without_advancing_stamps(self) -> None:
        cw.upsert(self.data, self.row, today="2026-11-06")
        self.edit("priority: Unassigned\n", "")
        self.edit("status: new\n", "")

        self.assertEqual(cw.upsert(self.data, self.row, today="2026-11-09"), "updated")

        fm = self.frontmatter()
        self.assertEqual(fm["priority"], "Unassigned")
        self.assertEqual(fm["status"], "new")
        self.assertEqual(fm["created"], datetime.datetime(2026, 11, 6, 0, 0))
        self.assertEqual(fm["updated"], datetime.datetime(2026, 11, 6, 0, 0))
        after = self.path.read_bytes()
        self.assertEqual(cw.upsert(self.data, self.row, today="2026-11-10"), "unchanged")
        self.assertEqual(self.path.read_bytes(), after)

    def test_legacy_shortlist_flag_migrates_to_status(self) -> None:
        cw.upsert(self.data, self.row, today="2026-11-06")
        self.edit("status: new", "shortlist: true")

        self.assertEqual(cw.upsert(self.data, self.row, today="2026-11-09"), "updated")

        fm = self.frontmatter()
        self.assertEqual(fm["status"], "shortlisted")
        self.assertNotIn("shortlist", fm)
        self.assertEqual(fm["updated"], datetime.datetime(2026, 11, 6, 0, 0))

    def test_legacy_dismissed_flag_migrates_to_status(self) -> None:
        cw.upsert(self.data, self.row, today="2026-11-06")
        self.edit("status: new", "dismissed: true")

        self.assertEqual(cw.upsert(self.data, self.row, today="2026-11-09"), "updated")

        fm = self.frontmatter()
        self.assertEqual(fm["status"], "dismissed")
        self.assertNotIn("dismissed", fm)
        self.assertEqual(fm["updated"], datetime.datetime(2026, 11, 6, 0, 0))

    def test_rerun_with_same_data_is_unchanged_and_untouched(self) -> None:
        self.write_initial()
        before = self.path.read_bytes()
        mtime = self.path.stat().st_mtime_ns

        status = cw.upsert(self.data, self.row)

        self.assertEqual(status, "unchanged")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.path.stat().st_mtime_ns, mtime)  # no write at all

    def test_source_property_change_is_updated(self) -> None:
        self.write_initial()
        status = cw.upsert(self.data, sample_cfp(location="Barcelona, Spain"))
        self.assertEqual(status, "updated")
        self.assertEqual(self.frontmatter()["location"], "Barcelona, Spain")


class TestPlaceholderLocation(WriterTestCase):
    """An unknown/blank incoming location must not erase a curated one."""

    def test_placeholder_location_is_not_written_over_curated(self) -> None:
        self.write_initial()
        created = self.frontmatter()["created"]
        self.edit("location: Online", "location: New York, USA")

        self.assertEqual(
            cw.upsert(self.data, sample_cfp(location="—"), today="2026-11-09"), "updated"
        )
        fm = self.frontmatter()
        self.assertEqual(fm["location"], "New York, USA")
        self.assertEqual(fm["created"], created)
        self.assertEqual(fm["updated"], datetime.datetime(2026, 11, 9, 0, 0))
        self.assertIs(fm["conflict"], True)
        self.assertNotIn("conflict_fields", fm)
        text = self.path.read_text(encoding="utf-8")
        self.assertIn("## Conflict", text)
        self.assertIn("location: kept `New York, USA`, source says `—`", text)

        # The same blank source on the next run keeps the conflict without
        # rewriting the note or duplicating the section.
        before = self.path.read_bytes()
        self.assertEqual(cw.upsert(self.data, sample_cfp(location="—"), today="2026-11-10"), "unchanged")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.path.read_text(encoding="utf-8").count("## Conflict"), 1)

    def test_empty_location_is_not_written_over_curated(self) -> None:
        self.write_initial()
        self.edit("location: Online", "location: New York, USA")

        self.assertEqual(
            cw.upsert(self.data, sample_cfp(location=""), today="2026-11-09"), "updated"
        )
        self.assertEqual(self.frontmatter()["location"], "New York, USA")
        self.assertIs(self.frontmatter()["conflict"], True)

    def test_source_catching_up_clears_the_conflict(self) -> None:
        self.write_initial()
        self.edit("location: Online", "location: New York, USA")
        cw.upsert(self.data, sample_cfp(location="—"), today="2026-11-09")
        self.assertIs(self.frontmatter()["conflict"], True)

        self.assertEqual(
            cw.upsert(self.data, sample_cfp(location="New York, USA"), today="2026-11-10"),
            "updated",
        )
        fm = self.frontmatter()
        self.assertEqual(fm["location"], "New York, USA")
        self.assertNotIn("conflict", fm)
        self.assertNotIn("conflict_fields", fm)
        self.assertNotIn("## Conflict", self.path.read_text(encoding="utf-8"))

    def test_placeholder_location_still_writes_a_new_note(self) -> None:
        status = cw.upsert(self.data, sample_cfp(location="—"))
        self.assertEqual(status, "new")
        self.assertEqual(self.frontmatter()["location"], "—")

    def test_real_location_still_overrides(self) -> None:
        self.write_initial()
        self.edit("location: Online", "location: New York, USA")

        self.assertEqual(
            cw.upsert(self.data, sample_cfp(location="Barcelona, Spain")), "updated"
        )
        self.assertEqual(self.frontmatter()["location"], "Barcelona, Spain")

    def test_quoting_difference_alone_is_unchanged(self) -> None:
        # SEMANTIC compare: re-quoting a value must not force a rewrite.
        self.write_initial()
        self.edit("location: Online", 'location: "Online"')
        before = self.path.read_bytes()
        self.assertEqual(cw.upsert(self.data, self.row), "unchanged")
        self.assertEqual(self.path.read_bytes(), before)


class TestCuratedConflicts(WriterTestCase):
    """``curated_fields: [field]`` keeps the note's value and flags the conflict."""

    def test_curated_location_keeps_note_value_on_a_real_source_change(self) -> None:
        self.write_initial()
        self.edit(
            "location: Online",
            "curated_fields: [location]\nlocation: New York, USA",
        )

        self.assertEqual(
            cw.upsert(self.data, sample_cfp(location="Barcelona, Spain"), today="2026-11-09"),
            "updated",
        )
        fm = self.frontmatter()
        self.assertEqual(fm["location"], "New York, USA")
        self.assertEqual(fm["curated_fields"], ["location"])
        self.assertIs(fm["conflict"], True)
        self.assertNotIn("conflict_fields", fm)
        self.assertIn(
            "location: kept `New York, USA`, source says `Barcelona, Spain`",
            self.path.read_text(encoding="utf-8"),
        )

    def test_removing_curated_lets_the_source_take_over(self) -> None:
        self.write_initial()
        self.edit(
            "location: Online",
            "curated_fields: [location]\nlocation: New York, USA",
        )
        cw.upsert(self.data, sample_cfp(location="Barcelona, Spain"), today="2026-11-09")
        self.assertIs(self.frontmatter()["conflict"], True)

        self.edit("curated_fields: [location]\n", "")
        self.assertEqual(
            cw.upsert(self.data, sample_cfp(location="Barcelona, Spain"), today="2026-11-10"),
            "updated",
        )
        fm = self.frontmatter()
        self.assertEqual(fm["location"], "Barcelona, Spain")
        self.assertNotIn("conflict", fm)
        self.assertNotIn("## Conflict", self.path.read_text(encoding="utf-8"))

    def test_conflict_section_is_writer_owned(self) -> None:
        self.write_initial()
        self.edit("location: Online", "curated_fields: [location]\nlocation: New York, USA")
        cw.upsert(self.data, sample_cfp(location="Barcelona, Spain"), today="2026-11-09")
        self.edit("source says `Barcelona, Spain`", "source says `somewhere else`")

        self.assertEqual(
            cw.upsert(self.data, sample_cfp(location="Barcelona, Spain"), today="2026-11-10"),
            "updated",
        )
        self.assertIn(
            "source says `Barcelona, Spain`",
            self.path.read_text(encoding="utf-8"),
        )

    def test_curated_country_and_urls_are_checked(self) -> None:
        self.write_initial()
        self.edit(
            "country: Online",
            "curated_fields: [country, event_url]\ncountry: USA",
        )

        status = cw.upsert(
            self.data,
            sample_cfp(country="Spain", event_url="https://changed.example"),
            today="2026-11-09",
        )

        self.assertEqual(status, "updated")
        fm = self.frontmatter()
        self.assertEqual(fm["country"], "USA")
        self.assertEqual(fm["event_url"], "https://powerplatform.com")
        self.assertNotIn("conflict_fields", fm)
        text = self.path.read_text(encoding="utf-8")
        self.assertIn("country: kept `USA`, source says `Spain`", text)
        self.assertIn(
            "event_url: kept `https://powerplatform.com`, source says `https://changed.example`",
            text,
        )

    def test_normalize_preserves_curated_and_the_conflict_section(self) -> None:
        self.write_initial()
        self.edit("location: Online", "curated_fields: [location]\nlocation: New York, USA")
        cw.upsert(self.data, sample_cfp(location="Barcelona, Spain"), today="2026-11-09")
        before = self.path.read_bytes()

        self.assertTrue(cw.normalize_file(self.path, today="2026-11-10"))

        self.assertEqual(self.path.read_bytes(), before)
        fm = self.frontmatter()
        self.assertEqual(fm["curated_fields"], ["location"])
        self.assertIs(fm["conflict"], True)
        self.assertNotIn("conflict_fields", fm)
        self.assertIn("## Conflict", self.path.read_text(encoding="utf-8"))

    def test_new_source_topics_are_merged_with_existing_topics(self) -> None:
        self.write_initial()
        status = cw.upsert(self.data, sample_cfp(topics=["microsoft", "cloud", "ai"]))
        self.assertEqual(status, "updated")
        self.assertEqual(
            self.frontmatter()["topics"],
            ["microsoft", "cloud", "automation", "ai"],
        )

    def test_existing_file_without_frontmatter_is_updated(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("just a body, no frontmatter\n", encoding="utf-8")
        status = cw.upsert(self.data, self.row)
        self.assertEqual(status, "updated")
        text = self.path.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\n"))
        self.assertIn("type: cfp", text)


class TestCuratedClose(WriterTestCase):
    """``curated_fields: [cfp_close]`` keeps a corrected deadline.

    The feed is often wrong about a deadline, so the note's value wins and the
    conflict is visible. The note *path* stays source-driven, so a curated close
    never renames the file.
    """

    def curate_close(self, value: str) -> None:
        self.edit(
            "cfp_close: 2026-11-30",
            f"curated_fields: [cfp_close]\ncfp_close: {value}",
        )

    def test_curated_close_keeps_note_value_and_flags_conflict(self) -> None:
        self.write_initial()
        self.curate_close("2026-12-15")

        self.assertEqual(cw.upsert(self.data, self.row, today="2026-11-21"), "updated")

        fm = self.frontmatter()
        self.assertEqual(cw._as_str(fm["cfp_close"]), "2026-12-15")
        self.assertEqual(fm["curated_fields"], ["cfp_close"])
        self.assertIs(fm["conflict"], True)
        self.assertIn(
            "cfp_close: kept `2026-12-15`, source says `2026-11-30`",
            self.path.read_text(encoding="utf-8"),
        )
        self.assertTrue(self.path.is_file())  # path still follows the source row

        # The curated value settles: the next identical refresh writes nothing.
        before = self.path.read_bytes()
        self.assertEqual(cw.upsert(self.data, self.row, today="2026-11-22"), "unchanged")
        self.assertEqual(self.path.read_bytes(), before)

    def test_removing_curated_close_lets_the_source_take_over(self) -> None:
        self.write_initial()
        self.curate_close("2026-12-15")
        cw.upsert(self.data, self.row, today="2026-11-21")
        self.assertIs(self.frontmatter()["conflict"], True)

        self.edit("curated_fields: [cfp_close]\n", "")
        self.assertEqual(cw.upsert(self.data, self.row, today="2026-11-22"), "updated")

        fm = self.frontmatter()
        self.assertEqual(cw._as_str(fm["cfp_close"]), "2026-11-30")
        self.assertNotIn("conflict", fm)
        self.assertNotIn("## Conflict", self.path.read_text(encoding="utf-8"))

    def test_unsupported_curated_entry_warns_without_owning_the_field(self) -> None:
        # ``event_date`` drives identity, so it stays source-owned. The entry is
        # still read, so it must be reported instead of silently ignored.
        self.write_initial()
        self.edit(
            "cfp_close: 2026-11-30",
            "curated_fields: [event_date]\ncfp_close: 2026-11-30",
        )

        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            status = cw.upsert(self.data, self.row, today="2026-11-21")

        self.assertEqual(status, "unchanged")
        message = stderr.getvalue()
        self.assertIn("cannot curate event_date", message)
        self.assertIn("supported: location, country, cfp_close", message)


class TestMergeCuration(WriterTestCase):
    """A curated value on a superseded note survives the merge into the target."""

    def duplicate(self, location="Online", curated=(), event_url=None) -> Path:
        """Write a second note for the same CFP and return its path."""
        row = sample_cfp(name="Power Platform Days Barcelona 2026 Duplicate")
        self.assertEqual(
            cw.upsert(self.data, row, today="2026-11-06", deduplicate=False), "new"
        )
        path = cw.note_path(self.data, row)
        text = path.read_text(encoding="utf-8")
        text = text.replace("location: Online", f"location: {location}")
        if event_url:
            text = text.replace(
                "event_url: https://powerplatform.com", f"event_url: {event_url}"
            )
        if curated:
            text = text.replace(
                "submissions: []",
                f"submissions: []\ncurated_fields: [{', '.join(curated)}]",
            )
        path.write_text(text, encoding="utf-8")
        return path

    def test_merge_migrates_a_curated_value_from_a_duplicate(self) -> None:
        self.write_initial()
        updated_before = self.frontmatter()["updated"]
        duplicate = self.duplicate(location="New York, USA", curated=["location"])

        self.assertEqual(cw.merge_curation(self.path, [duplicate], self.data), "updated")

        fm = self.frontmatter()
        self.assertEqual(fm["location"], "New York, USA")
        self.assertEqual(fm["curated_fields"], ["location"])
        self.assertEqual(
            fm["replaces"], [duplicate.relative_to(self.data).as_posix()]
        )
        self.assertEqual(fm["updated"], updated_before)  # curation, not a refresh

    def test_merge_keeps_the_live_targets_own_curated_value(self) -> None:
        self.write_initial()
        self.edit("location: Online", "curated_fields: [location]\nlocation: Paris, France")
        duplicate = self.duplicate(location="New York, USA", curated=["location"])

        cw.merge_curation(self.path, [duplicate], self.data)

        fm = self.frontmatter()
        self.assertEqual(fm["location"], "Paris, France")
        self.assertEqual(fm["curated_fields"], ["location"])

    def test_merge_does_not_copy_an_uncurated_value(self) -> None:
        self.write_initial()
        duplicate = self.duplicate(location="New York, USA")

        cw.merge_curation(self.path, [duplicate], self.data)

        fm = self.frontmatter()
        self.assertEqual(fm["location"], "Online")
        self.assertNotIn("curated_fields", fm)

    def test_merge_migrates_a_curated_event_url(self) -> None:
        self.write_initial()
        duplicate = self.duplicate(curated=["event_url"], event_url="https://fixed.example")

        cw.merge_curation(self.path, [duplicate], self.data)

        fm = self.frontmatter()
        self.assertEqual(fm["event_url"], "https://fixed.example")
        self.assertEqual(fm["curated_fields"], ["event_url"])

    def test_merge_skips_an_empty_curated_value(self) -> None:
        self.write_initial()
        duplicate = self.duplicate(location='""', curated=["location"])

        cw.merge_curation(self.path, [duplicate], self.data)

        fm = self.frontmatter()
        self.assertEqual(fm["location"], "Online")
        self.assertEqual(fm["curated_fields"], ["location"])

    def test_second_merge_is_unchanged(self) -> None:
        self.write_initial()
        duplicate = self.duplicate(location="New York, USA", curated=["location"])
        cw.merge_curation(self.path, [duplicate], self.data)
        before = self.path.read_bytes()

        self.assertEqual(cw.merge_curation(self.path, [duplicate], self.data), "unchanged")
        self.assertEqual(self.path.read_bytes(), before)


class TestEventNameMigration(WriterTestCase):
    """The stored event name uses ``event_name`` instead of legacy ``name``."""

    def test_new_note_uses_event_name_without_legacy_name(self) -> None:
        self.write_initial()

        fm = self.frontmatter()
        self.assertEqual(fm["event_name"], self.row.name)
        self.assertNotIn("name", fm)
        self.assertIn(
            "\nevent_name: Power Platform Days Barcelona 2026\n",
            self.path.read_text(encoding="utf-8"),
        )

    def test_normalize_migrates_legacy_name_without_advancing_stamps(self) -> None:
        cw.upsert(self.data, self.row, today="2026-11-06")
        self.edit(
            "event_name: Power Platform Days Barcelona 2026",
            "name: Power Platform Days Barcelona 2026",
        )

        self.assertTrue(cw.normalize_file(self.path, today="2026-11-09"))

        fm = self.frontmatter()
        self.assertEqual(fm["event_name"], self.row.name)
        self.assertNotIn("name", fm)
        self.assertEqual(fm["created"], datetime.datetime(2026, 11, 6, 0, 0))
        self.assertEqual(fm["updated"], datetime.datetime(2026, 11, 6, 0, 0))
        after = self.path.read_bytes()
        cw.normalize_file(self.path, today="2026-11-10")
        self.assertEqual(self.path.read_bytes(), after)

    def test_refresh_migrates_legacy_name_without_advancing_updated(self) -> None:
        cw.upsert(self.data, self.row, today="2026-11-06")
        self.edit(
            "event_name: Power Platform Days Barcelona 2026",
            "name: Power Platform Days Barcelona 2026",
        )

        self.assertEqual(cw.upsert(self.data, self.row, today="2026-11-09"), "updated")

        fm = self.frontmatter()
        self.assertEqual(fm["event_name"], self.row.name)
        self.assertNotIn("name", fm)
        self.assertEqual(fm["updated"], datetime.datetime(2026, 11, 6, 0, 0))
        before = self.path.read_bytes()
        self.assertEqual(cw.upsert(self.data, self.row, today="2026-11-10"), "unchanged")
        self.assertEqual(self.path.read_bytes(), before)


class TestEventType(WriterTestCase):
    """Event types are inferred when unset and sticky once present."""

    def test_inference_uses_controlled_types_and_conference_fallback(self) -> None:
        cases = {
            "Global Tech Conference 2027": "conference",
            "DevOps Days": "conference",
            "vLLM Toronto Meetup": "meetup",
            "CNCF Montreal: 2026 Meetups": "meetup",
            "Kubernetes Meet-up Berlin": "meetup",
            "Orlando .NET User Group": "meetup",
            "PowerShell UserGroup Innsalzach": "meetup",
            "Baton Rouge User Groups": "meetup",
            "Azure User-Group Norway": "meetup",
            "Ubuntu Summit": "summit",
            "OpenEmbedded Workshop 2027": "workshop",
            "FABCON 2027 - WORKSHOPS": "workshop",
            "AI Hackathon Europe": "hackathon",
            "Weekly Webinar": "webinar",
        }
        for name, expected in cases.items():
            with self.subTest(name=name):
                self.assertEqual(cw.infer_event_type(name), expected)
        self.assertEqual(
            cw.EVENT_TYPES,
            (
                "conference",
                "meetup",
                "summit",
                "workshop",
                "hackathon",
                "webinar",
                "other",
            ),
        )

    def test_custom_event_type_keywords_are_configurable(self) -> None:
        keywords = {"meetup": ["code camp", "user group"]}
        cases = {
            "Cloud Code Camps": "meetup",
            "Cloud code-camp": "meetup",
            "Cloud codecamp": "meetup",
            "Azure UserGroups 2027": "meetup",
            "Global Summit": "conference",
        }
        with mock.patch.object(config, "EVENT_TYPE_KEYWORDS", keywords):
            for name, expected in cases.items():
                with self.subTest(name=name):
                    self.assertEqual(cw.infer_event_type(name), expected)

    def test_invalid_event_type_keyword_config_fails_closed(self) -> None:
        cases = (
            "not-a-mapping",
            {"summit": []},
            {"summit": "summit"},
            {"summit": [""]},
            {"summit": ["---"]},
            {"summit": [None]},
            {"conference": ["conference"]},
            {"unknown": ["example"]},
        )
        for configured in cases:
            with self.subTest(configured=configured):
                with mock.patch.object(config, "EVENT_TYPE_KEYWORDS", configured):
                    with self.assertRaisesRegex(ValueError, "EVENT_TYPE_KEYWORDS"):
                        cw.infer_event_type("Example Summit")

    def test_new_note_defaults_to_conference(self) -> None:
        self.write_initial()

        self.assertEqual(self.frontmatter()["event_type"], "conference")
        self.assertIn(
            "event_date: 2026-12-19\nevent_type: conference\nlocation: Online",
            self.path.read_text(encoding="utf-8"),
        )

    def test_existing_event_type_survives_noop_and_source_update(self) -> None:
        self.write_initial()
        self.edit("event_type: conference", "event_type: summit")
        edited = self.path.read_bytes()

        # Even a conflicting incoming value is ignored when the note has one.
        status = cw.upsert(self.data, sample_cfp(event_type="webinar"))
        self.assertEqual(status, "unchanged")
        self.assertEqual(self.path.read_bytes(), edited)

        status = cw.upsert(
            self.data,
            sample_cfp(location="Barcelona, Spain", event_type="webinar"),
        )
        self.assertEqual(status, "updated")
        self.assertEqual(self.frontmatter()["event_type"], "summit")

    def test_missing_event_type_backfills_without_advancing_updated(self) -> None:
        self.assertEqual(cw.upsert(self.data, self.row, today="2026-11-06"), "new")
        self.edit("event_type: conference\n", "")

        status = cw.upsert(self.data, self.row, today="2026-11-09")

        self.assertEqual(status, "updated")
        fm = self.frontmatter()
        self.assertEqual(fm["event_type"], "conference")
        self.assertEqual(fm["created"], datetime.datetime(2026, 11, 6, 0, 0))
        self.assertEqual(fm["updated"], datetime.datetime(2026, 11, 6, 0, 0))
        before = self.path.read_bytes()
        self.assertEqual(cw.upsert(self.data, self.row, today="2026-11-10"), "unchanged")
        self.assertEqual(self.path.read_bytes(), before)

    def test_normalize_backfills_event_type_without_advancing_updated(self) -> None:
        self.assertEqual(cw.upsert(self.data, self.row, today="2026-11-06"), "new")
        self.edit("event_type: conference\n", "")

        self.assertTrue(cw.normalize_file(self.path, today="2026-11-09"))

        fm = self.frontmatter()
        self.assertEqual(fm["event_type"], "conference")
        self.assertEqual(fm["updated"], datetime.datetime(2026, 11, 6, 0, 0))
        after_first = self.path.read_bytes()
        cw.normalize_file(self.path, today="2026-11-10")
        self.assertEqual(self.path.read_bytes(), after_first)


class TestMeetupExclusion(WriterTestCase):
    """Resolved meetups stay out of live data and never enter a manifest."""

    def setUp(self) -> None:
        super().setUp()
        self.row = sample_cfp(name="vLLM Toronto Meetup")
        self.path = cw.note_path(self.data, self.row)

    def test_new_meetup_is_skipped_and_not_produced(self) -> None:
        counts = {"new": 0, "updated": 0, "unchanged": 0, "skipped": 0}
        produced = []

        status = cw.upsert_counted(self.data, self.row, counts, produced)

        self.assertEqual(status, "skipped")
        self.assertEqual(counts["skipped"], 1)
        self.assertEqual(produced, [])
        self.assertFalse(self.path.exists())

    def test_user_group_name_is_skipped_when_meetups_are_excluded(self) -> None:
        row = sample_cfp(
            name="PowerShell UserGroup Innsalzach",
        )

        self.assertEqual(cw.upsert(self.data, row), "skipped")
        self.assertFalse(cw.note_path(self.data, row).exists())

    def test_config_can_allow_meetups(self) -> None:
        with mock.patch.object(config, "EVENT_TYPES", list(cw.EVENT_TYPES)):
            self.assertEqual(cw.upsert(self.data, self.row), "new")
        self.assertTrue(self.path.is_file())
        self.assertEqual(self.frontmatter()["event_type"], "meetup")

    def test_config_can_exclude_other_types(self) -> None:
        summit = sample_cfp(name="Example Summit")
        with mock.patch.object(config, "EVENT_TYPES", ["conference"]):
            self.assertEqual(cw.upsert(self.data, summit), "skipped")
        self.assertFalse(cw.note_path(self.data, summit).exists())

    def test_empty_or_invalid_allow_list_fails_closed(self) -> None:
        for configured in ([], ["conference", "telepathy"]):
            with self.subTest(configured=configured):
                with mock.patch.object(config, "EVENT_TYPES", configured):
                    with self.assertRaisesRegex(ValueError, "EVENT_TYPES"):
                        cw.upsert(self.data, self.row)
                self.assertFalse(self.path.exists())

    def test_explicit_conference_override_survives_a_meetup_name(self) -> None:
        self.assertEqual(
            cw.upsert(self.data, sample_cfp(name=self.row.name, event_type="conference")),
            "new",
        )
        self.assertEqual(cw.upsert(self.data, self.row), "unchanged")
        self.assertEqual(self.frontmatter()["event_type"], "conference")

    def test_existing_meetup_is_skipped_without_rewriting(self) -> None:
        self.assertEqual(
            cw.upsert(self.data, sample_cfp(name=self.row.name, event_type="conference")),
            "new",
        )
        self.edit("event_type: conference", "event_type: meetup")
        before = self.path.read_bytes()

        self.assertEqual(cw.upsert(self.data, self.row), "skipped")
        self.assertEqual(self.path.read_bytes(), before)

    def test_excluded_meetup_does_not_claim_a_replacements_cfp_url(self) -> None:
        self.assertEqual(
            cw.upsert(
                self.data,
                sample_cfp(
                    name=self.row.name,
                    event_type="conference",
                    source="developers.events",
                ),
            ),
            "new",
        )
        self.edit("event_type: conference", "event_type: meetup")
        cw.reset_cfp_url_index()

        replacement = sample_cfp(name="vLLM Toronto", source="open-tech-cfps")

        self.assertEqual(cw.upsert(self.data, replacement), "new")
        replacement_path = cw.note_path(self.data, replacement)
        self.assertTrue(replacement_path.is_file())


class TestIgnoredNames(WriterTestCase):
    """Configured literal fragments skip matching names from every source."""

    def test_ignore_names_match_anywhere_and_ignore_case(self) -> None:
        names = (
            ".NET Conf 2027",
            "Azure .NET Developer Days",
            "ASP.net Core Conference",
        )
        with mock.patch.object(config, "IGNORE_NAMES", [".NET"]):
            for name in names:
                with self.subTest(name=name):
                    row = sample_cfp(name=name)
                    self.assertTrue(cw.event_name_is_ignored(name))
                    self.assertEqual(cw.upsert(self.data, row), "skipped")
                    self.assertFalse(cw.note_path(self.data, row).exists())

            self.assertFalse(cw.event_name_is_ignored("Power Platform Days"))
            self.assertEqual(cw.upsert(self.data, self.row), "new")
            self.assertTrue(self.path.is_file())

    def test_ignored_name_is_not_recorded_as_produced(self) -> None:
        counts = {"new": 0, "updated": 0, "unchanged": 0, "skipped": 0}
        produced = []
        row = sample_cfp(name="Azure .NET Developer Days")
        with mock.patch.object(config, "IGNORE_NAMES", [".NET"]):
            status = cw.upsert_counted(self.data, row, counts, produced)

        self.assertEqual(status, "skipped")
        self.assertEqual(counts["skipped"], 1)
        self.assertEqual(produced, [])

    def test_invalid_ignore_names_fail_before_writes(self) -> None:
        for configured in (".NET", [""], [None]):
            with self.subTest(configured=configured):
                with mock.patch.object(config, "IGNORE_NAMES", configured):
                    with self.assertRaisesRegex(ValueError, "IGNORE_NAMES"):
                        cw.upsert(self.data, self.row)
                self.assertFalse(self.path.exists())


class TestTopicsPreserved(WriterTestCase):
    """Existing topics accumulate; only unseen incoming topics are appended.

    Matching is case-insensitive (``AI`` matches ``ai``): a
    capitalization-only upstream change never appends, and a genuinely new
    value keeps the first-seen spelling.
    """

    def test_user_added_topic_does_not_trigger_a_rewrite(self) -> None:
        self.write_initial()
        self.edit(
            "topics: [microsoft, cloud, automation]",
            "topics: [microsoft, cloud, automation, custom]",
        )
        edited = self.path.read_bytes()

        status = cw.upsert(self.data, self.row)

        self.assertEqual(status, "unchanged")
        self.assertEqual(self.path.read_bytes(), edited)

    def test_removed_source_topics_are_preserved_without_a_rewrite(self) -> None:
        self.write_initial()
        before = self.path.read_bytes()

        status = cw.upsert(self.data, sample_cfp(topics=["microsoft"]))

        self.assertEqual(status, "unchanged")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(
            self.frontmatter()["topics"], ["microsoft", "cloud", "automation"]
        )

    def test_source_topic_reordering_does_not_rewrite_or_reorder(self) -> None:
        self.write_initial()
        before = self.path.read_bytes()

        status = cw.upsert(
            self.data,
            sample_cfp(topics=["automation", "cloud", "microsoft"]),
        )

        self.assertEqual(status, "unchanged")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(
            self.frontmatter()["topics"], ["microsoft", "cloud", "automation"]
        )

    def test_existing_topics_survive_another_source_update(self) -> None:
        self.write_initial()
        self.edit(
            "topics: [microsoft, cloud, automation]",
            "topics: [custom, microsoft]",
        )

        status = cw.upsert(
            self.data,
            sample_cfp(
                location="Barcelona, Spain",
                topics=["microsoft", "cloud", "ai"],
            ),
        )

        self.assertEqual(status, "updated")
        fm = self.frontmatter()
        self.assertEqual(fm["location"], "Barcelona, Spain")
        self.assertEqual(fm["topics"], ["custom", "microsoft", "cloud", "ai"])

    def test_new_topic_update_is_a_noop_on_the_next_refresh(self) -> None:
        self.assertEqual(cw.upsert(self.data, self.row, today="2026-11-06"), "new")
        incoming = sample_cfp(
            topics=["microsoft", "cloud", "automation", "ai"]
        )
        self.assertEqual(cw.upsert(self.data, incoming, today="2026-11-09"), "updated")
        self.assertEqual(self.frontmatter()["updated"], datetime.datetime(2026, 11, 9, 0, 0))
        before = self.path.read_bytes()

        status = cw.upsert(self.data, incoming, today="2026-11-10")

        self.assertEqual(status, "unchanged")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.frontmatter()["updated"], datetime.datetime(2026, 11, 9, 0, 0))

    def test_duplicate_new_incoming_topics_are_appended_once(self) -> None:
        self.write_initial()

        status = cw.upsert(
            self.data,
            sample_cfp(
                topics=["microsoft", "cloud", "automation", "ai", "ai"]
            ),
        )

        self.assertEqual(status, "updated")
        self.assertEqual(
            self.frontmatter()["topics"],
            ["microsoft", "cloud", "automation", "ai"],
        )

    def test_case_variant_existing_topics_do_not_rewrite(self) -> None:
        self.write_initial()
        before = self.path.read_bytes()

        status = cw.upsert(
            self.data,
            sample_cfp(topics=["Microsoft", "CLOUD", "Automation"]),
        )

        self.assertEqual(status, "unchanged")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(
            self.frontmatter()["topics"], ["microsoft", "cloud", "automation"]
        )

    def test_case_variant_new_topic_appends_first_seen_spelling_once(self) -> None:
        self.write_initial()

        status = cw.upsert(
            self.data,
            sample_cfp(topics=["Microsoft", "ai", "AI"]),
        )

        self.assertEqual(status, "updated")
        self.assertEqual(
            self.frontmatter()["topics"],
            ["microsoft", "cloud", "automation", "ai"],
        )


class TestCreatedUpdated(WriterTestCase):
    """``created``/``updated`` are pipeline stamps written on every note.

    ``created`` is sticky (set at note birth, preserved across refreshes);
    ``updated`` advances to the run date only when a source change rewrites
    the note. A stamp back-fill (missing/garbled) mirrors ``created`` instead
    of counting as an update. Neither is part of the source-prop compare, so a
    no-op refresh stays byte-for-byte untouched.
    """

    def test_stamps_are_writer_owned_keys(self) -> None:
        self.assertIn("created", cw.KNOWN_FM_KEYS)
        self.assertNotIn("created", cw.SOURCE_SCALAR_FIELDS)
        self.assertNotIn("created", cw.LIST_FIELDS)

    def test_new_note_gets_today_for_both_stamps(self) -> None:
        self.assertEqual(cw.upsert(self.data, self.row, today="2026-11-06"), "new")
        fm = self.frontmatter()
        self.assertEqual(fm["created"], datetime.datetime(2026, 11, 6, 0, 0))
        self.assertEqual(fm["updated"], datetime.datetime(2026, 11, 6, 0, 0))

    def test_noop_refresh_preserves_stamps_and_touches_nothing(self) -> None:
        cw.upsert(self.data, self.row, today="2026-11-06")
        before = self.path.read_bytes()
        mtime = self.path.stat().st_mtime_ns

        self.assertEqual(cw.upsert(self.data, self.row, today="2026-11-07"), "unchanged")

        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.path.stat().st_mtime_ns, mtime)
        fm = self.frontmatter()
        self.assertEqual(fm["created"], datetime.datetime(2026, 11, 6, 0, 0))
        self.assertEqual(fm["updated"], datetime.datetime(2026, 11, 6, 0, 0))

    def test_source_change_bumps_updated_but_preserves_created(self) -> None:
        cw.upsert(self.data, self.row, today="2026-11-06")
        self.assertEqual(
            cw.upsert(self.data, sample_cfp(location="Barcelona, Spain"), today="2026-11-09"),
            "updated",
        )
        fm = self.frontmatter()
        self.assertEqual(fm["created"], datetime.datetime(2026, 11, 6, 0, 0))
        self.assertEqual(fm["updated"], datetime.datetime(2026, 11, 9, 0, 0))

    def test_note_missing_stamps_is_backfilled_on_refresh(self) -> None:
        # A note created before the stamps existed: props match, so the only
        # reason to rewrite is the missing stamp back-fill.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            "---\ntype: cfp\nname: Power Platform Days Barcelona 2026\n"
            "event_date: 2026-12-19\nlocation: Online\ncountry: Online\n"
            "cfp_close: 2026-11-30\ntopics: [microsoft, cloud, automation]\n"
            "event_url: https://powerplatform.com\n"
            "cfp_url: https://sessionize.com/power-platform-days-barcelona-2026/\n"
            "source: developers.events\npriority: Unassigned\nstatus: new\nsubmissions: []\n---\n\n"
            "## Notes\n\n_Add notes here._\n",
            encoding="utf-8",
        )
        self.assertEqual(cw.upsert(self.data, self.row, today="2026-11-06"), "updated")
        fm = self.frontmatter()
        self.assertEqual(fm["created"], datetime.datetime(2026, 11, 6, 0, 0))
        self.assertEqual(fm["updated"], datetime.datetime(2026, 11, 6, 0, 0))

    def test_garbled_stamp_backfills_to_created(self) -> None:
        cw.upsert(self.data, self.row, today="2026-11-06")
        self.edit("updated: 2026-11-06T00:00:00", 'updated: "soon"')
        # Props match, so this is a stamp back-fill, not a data update:
        # ``updated`` mirrors ``created`` instead of jumping to the run date.
        self.assertEqual(cw.upsert(self.data, self.row, today="2026-11-09"), "updated")
        self.assertEqual(self.frontmatter()["updated"], datetime.datetime(2026, 11, 6, 0, 0))

    def test_missing_updated_backfills_to_created(self) -> None:
        # An existing note that already carries ``created`` gets ``updated``
        # equal to it, not to today's date.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            "---\ntype: cfp\nname: Power Platform Days Barcelona 2026\n"
            "event_date: 2026-12-19\nlocation: Online\ncountry: Online\n"
            "cfp_close: 2026-11-30\ntopics: [microsoft, cloud, automation]\n"
            "event_url: https://powerplatform.com\n"
            "cfp_url: https://sessionize.com/power-platform-days-barcelona-2026/\n"
            "source: developers.events\npriority: Unassigned\nstatus: new\nsubmissions: []\n"
            "created: 2025-03-04\n---\n\n## Notes\n\n_Add notes here._\n",
            encoding="utf-8",
        )
        self.assertEqual(cw.upsert(self.data, self.row, today="2026-11-09"), "updated")
        fm = self.frontmatter()
        self.assertEqual(fm["created"], datetime.datetime(2025, 3, 4, 0, 0))
        self.assertEqual(fm["updated"], datetime.datetime(2025, 3, 4, 0, 0))

    def test_missing_created_backfills_to_updated(self) -> None:
        # The mirror case: a lone ``updated`` dates ``created``, so a back-fill
        # never produces created > updated.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            "---\ntype: cfp\nname: Power Platform Days Barcelona 2026\n"
            "event_date: 2026-12-19\nlocation: Online\ncountry: Online\n"
            "cfp_close: 2026-11-30\ntopics: [microsoft, cloud, automation]\n"
            "event_url: https://powerplatform.com\n"
            "cfp_url: https://sessionize.com/power-platform-days-barcelona-2026/\n"
            "source: developers.events\npriority: Unassigned\nstatus: new\nsubmissions: []\n"
            "updated: 2025-03-04\n---\n\n## Notes\n\n_Add notes here._\n",
            encoding="utf-8",
        )
        self.assertEqual(cw.upsert(self.data, self.row, today="2026-11-09"), "updated")
        fm = self.frontmatter()
        self.assertEqual(fm["created"], datetime.datetime(2025, 3, 4, 0, 0))
        self.assertEqual(fm["updated"], datetime.datetime(2025, 3, 4, 0, 0))

    def test_user_stamps_do_not_force_rewrites(self) -> None:
        # Hand-maintained stamps are not compared: a note whose stamps differ
        # from today's date still reports unchanged.
        cw.upsert(self.data, self.row, today="2026-11-06")
        self.edit("created: 2026-11-06T00:00:00", "created: 2025-01-02T00:00:00")
        self.assertEqual(cw.upsert(self.data, self.row, today="2030-05-05"), "unchanged")
        self.assertEqual(self.frontmatter()["created"], datetime.datetime(2025, 1, 2, 0, 0))

    def test_normalize_backfills_missing_stamps_and_is_idempotent(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            "---\ntype: cfp\nname: Power Platform Days Barcelona 2026\n"
            "event_date: 2026-12-19\nlocation: Online\ncountry: Online\n"
            "cfp_close: 2026-11-30\ntopics: [microsoft, cloud, automation]\n"
            "event_url: https://powerplatform.com\n"
            "cfp_url: https://sessionize.com/power-platform-days-barcelona-2026/\n"
            "source: developers.events\npriority: Unassigned\nstatus: new\nsubmissions: []\n---\n\n"
            "## Notes\n\n_Add notes here._\n",
            encoding="utf-8",
        )
        self.assertTrue(cw.normalize_file(self.path, today="2026-11-06"))
        fm = self.frontmatter()
        self.assertEqual(fm["created"], datetime.datetime(2026, 11, 6, 0, 0))
        self.assertEqual(fm["updated"], datetime.datetime(2026, 11, 6, 0, 0))
        after = self.path.read_bytes()
        cw.normalize_file(self.path, today="2026-11-06")
        self.assertEqual(self.path.read_bytes(), after)  # idempotent: stamps kept

    def test_normalize_preserves_existing_stamps(self) -> None:
        cw.upsert(self.data, self.row, today="2026-11-06")
        self.edit("updated: 2026-11-06T00:00:00", "updated: 2026-11-07T00:00:00")
        self.assertTrue(cw.normalize_file(self.path, today="2026-11-20"))
        self.assertEqual(self.frontmatter()["updated"], datetime.datetime(2026, 11, 7, 0, 0))

    def test_normalize_mirrors_created_when_updated_is_missing(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            "---\ntype: cfp\nname: Power Platform Days Barcelona 2026\n"
            "event_date: 2026-12-19\nlocation: Online\ncountry: Online\n"
            "cfp_close: 2026-11-30\ntopics: [microsoft, cloud, automation]\n"
            "event_url: https://powerplatform.com\n"
            "cfp_url: https://sessionize.com/power-platform-days-barcelona-2026/\n"
            "source: developers.events\npriority: Unassigned\nstatus: new\nsubmissions: []\n"
            "created: 2025-03-04\n---\n\n## Notes\n\n_Add notes here._\n",
            encoding="utf-8",
        )
        self.assertTrue(cw.normalize_file(self.path, today="2026-11-09"))
        fm = self.frontmatter()
        self.assertEqual(fm["created"], datetime.datetime(2025, 3, 4, 0, 0))
        self.assertEqual(fm["updated"], datetime.datetime(2025, 3, 4, 0, 0))


class TestUserContentPreserved(WriterTestCase):
    def test_user_edits_do_not_trigger_a_rewrite(self) -> None:
        self.write_initial()
        self.edit("status: new", "status: shortlisted")
        self.edit(
            "source: developers.events", "source: developers.events\npriority: P1"
        )
        self.edit("_Add notes here._", "My own notes about this CFP.")
        edited = self.path.read_bytes()

        status = cw.upsert(self.data, self.row)

        self.assertEqual(status, "unchanged")
        self.assertEqual(self.path.read_bytes(), edited)  # edits intact

    def test_extra_properties_survive_a_genuine_update(self) -> None:
        self.write_initial()
        extras = (
            "source: developers.events\n"
            "priority_reason: strong lineup\n"
            "tags:\n"
            "  - speaking\n"
            "  - ai\n"
            "contact:\n"
            "  name: Sujee\n"
            "  slack: '@sujee'"
        )
        self.edit("source: developers.events", extras)

        status = cw.upsert(self.data, sample_cfp(location="Barcelona, Spain"))

        self.assertEqual(status, "updated")
        text = self.path.read_text(encoding="utf-8")
        self.assertIn("location: Barcelona, Spain", text)
        self.assertIn("priority_reason: strong lineup", text)
        self.assertIn("tags:\n  - speaking\n  - ai", text)
        self.assertIn("contact:\n  name: Sujee\n  slack: '@sujee'", text)

    def test_status_submissions_and_notes_survive_update(self) -> None:
        self.write_initial()
        self.edit("status: new", "status: shortlisted")
        self.edit("submissions: []", 'submissions: ["[[my-talk]]"]')
        self.edit("_Add notes here._", "Hello notes.")

        cw.upsert(self.data, sample_cfp(location="Barcelona, Spain"))

        fm = self.frontmatter()
        self.assertEqual(fm["status"], "shortlisted")
        self.assertEqual(fm["submissions"], ["[[my-talk]]"])
        self.assertIn("Hello notes.", self.path.read_text(encoding="utf-8"))

    def test_dismissed_status_survives_a_genuine_update(self) -> None:
        # ``status`` is user-managed research state. A source-driven rewrite
        # must keep it: losing it would resurrect a dismissed CFP in live views.
        self.write_initial()
        self.edit("status: new", "status: dismissed")

        status = cw.upsert(self.data, sample_cfp(location="Barcelona, Spain"))

        self.assertEqual(status, "updated")
        self.assertEqual(self.frontmatter()["status"], "dismissed")
        self.assertIn("status: dismissed", self.path.read_text(encoding="utf-8"))
        self.assertEqual(cw.upsert(self.data, sample_cfp(location="Barcelona, Spain")), "unchanged")

    def test_normalize_backfills_status_and_preserves_user_value(self) -> None:
        self.write_initial()
        self.edit("status: new\n", "")
        self.assertTrue(cw.normalize_file(self.path))
        self.assertEqual(self.frontmatter()["status"], "new")

        self.edit("status: new", "status: submitted")
        self.assertTrue(cw.normalize_file(self.path))
        self.assertEqual(self.frontmatter()["status"], "submitted")
        after = self.path.read_bytes()
        self.assertTrue(cw.normalize_file(self.path))
        self.assertEqual(self.path.read_bytes(), after)

    def test_known_key_is_not_treated_as_user_metadata(self) -> None:
        # A malformed known key must be regenerated, not preserved verbatim.
        self.write_initial()
        self.edit("location: Online", "location: WRONG")
        self.assertEqual(cw.upsert(self.data, self.row), "updated")
        self.assertEqual(self.frontmatter()["location"], "Online")

    def test_normalize_preserves_extras_and_is_idempotent(self) -> None:
        self.write_initial()
        self.edit(
            "source: developers.events",
            "source: developers.events\npriority_reason: strong lineup",
        )
        self.assertTrue(cw.normalize_file(self.path))
        after_first = self.path.read_bytes()
        self.assertIn(b"priority_reason: strong lineup", after_first)
        cw.normalize_file(self.path)
        self.assertEqual(self.path.read_bytes(), after_first)


class TestUserTags(WriterTestCase):
    """A hand-added ``tags`` property is user metadata: it must survive a refresh.

    ``topics`` is cumulative and accepts new source values (see
    ``TestTopicsPreserved``); ``tags`` remains separate personal metadata. It is
    not in :data:`cfp_writer.KNOWN_FM_KEYS`, so it is preserved verbatim.
    """

    def test_tags_is_not_a_writer_owned_key(self) -> None:
        self.assertNotIn("tags", cw.KNOWN_FM_KEYS)
        self.assertNotIn("tags", cw.SOURCE_SCALAR_FIELDS)
        self.assertNotIn("tags", cw.LIST_FIELDS)

    def test_added_tags_do_not_trigger_a_rewrite(self) -> None:
        self.write_initial()
        self.edit("submissions: []", "submissions: []\ntags: [ai, agents]")
        edited = self.path.read_bytes()

        status = cw.upsert(self.data, self.row)

        self.assertEqual(status, "unchanged")  # tags are not a source field
        self.assertEqual(self.path.read_bytes(), edited)

    def test_tags_survive_a_source_driven_rewrite(self) -> None:
        self.write_initial()
        self.edit("submissions: []", "submissions: []\ntags: [ai, agents]")

        status = cw.upsert(self.data, sample_cfp(location="Barcelona, Spain"))

        self.assertEqual(status, "updated")
        text = self.path.read_text(encoding="utf-8")
        self.assertIn("location: Barcelona, Spain", text)  # source field updated
        self.assertIn("tags: [ai, agents]", text)          # user tags kept

    def test_block_form_tags_survive_a_rewrite_verbatim(self) -> None:
        self.write_initial()
        self.edit("submissions: []", "submissions: []\ntags:\n  - conference/ai\n  - speaking")

        cw.upsert(self.data, sample_cfp(location="Barcelona, Spain"))  # forces a rewrite

        text = self.path.read_text(encoding="utf-8")
        self.assertIn("tags:\n  - conference/ai\n  - speaking", text)
        self.assertEqual(
            cw._read_frontmatter(self.path)[0]["tags"], ["conference/ai", "speaking"]
        )

    def test_tags_survive_next_to_status_and_notes(self) -> None:
        self.write_initial()
        self.edit("status: new", "status: shortlisted\ntags: [shortlist]")
        self.edit("_Add notes here._", "Worth submitting.")

        cw.upsert(self.data, sample_cfp(location="Barcelona, Spain"))

        fm = self.frontmatter()
        self.assertEqual(fm["status"], "shortlisted")
        self.assertEqual(fm["tags"], ["shortlist"])
        self.assertIn("Worth submitting.", self.path.read_text(encoding="utf-8"))

    def test_normalize_preserves_tags_and_is_idempotent(self) -> None:
        self.write_initial()
        self.edit("submissions: []", "submissions: []\ntags: [ai, agents]")

        self.assertTrue(cw.normalize_file(self.path))
        after_first = self.path.read_bytes()
        self.assertIn(b"tags: [ai, agents]", after_first)
        cw.normalize_file(self.path)
        self.assertEqual(self.path.read_bytes(), after_first)  # idempotent


class TestSourcePrecedence(WriterTestCase):
    """Shared slugs: a lower-priority source must not overwrite a higher one."""

    def test_lower_priority_source_does_not_overwrite(self) -> None:
        dev = sample_cfp(source="developers.events", location="London (UK)", country="UK")
        self.assertEqual(cw.upsert(self.data, dev), "new")

        confs = sample_cfp(source="confs.tech", location="London, U.K.", country="")
        self.assertEqual(cw.upsert(self.data, confs), "skipped")  # skipped, not overwritten

        fm = self.frontmatter()
        self.assertEqual(fm["source"], "developers.events")
        self.assertEqual(fm["location"], "London (UK)")
        self.assertEqual(fm["country"], "UK")

    def test_higher_priority_source_takes_over(self) -> None:
        self.assertEqual(cw.upsert(self.data, sample_cfp(source="confs.tech")), "new")
        self.assertEqual(cw.upsert(self.data, sample_cfp(source="developers.events")), "updated")
        self.assertEqual(self.frontmatter()["source"], "developers.events")

    def test_manual_beats_developers_events(self) -> None:
        self.assertEqual(cw.upsert(self.data, sample_cfp(source="developers.events")), "new")
        self.assertEqual(cw.upsert(self.data, sample_cfp(source="manual")), "updated")
        self.assertEqual(self.frontmatter()["source"], "manual")

    def test_unknown_source_ranks_lowest(self) -> None:
        self.assertEqual(cw.upsert(self.data, sample_cfp(source="developers.events")), "new")
        self.assertEqual(cw.upsert(self.data, sample_cfp(source="mystery.feed")), "skipped")
        self.assertEqual(self.frontmatter()["source"], "developers.events")

    def test_cfp_ninja_beats_confs_tech(self) -> None:
        self.assertEqual(cw.upsert(self.data, sample_cfp(source="confs.tech")), "new")
        self.assertEqual(cw.upsert(self.data, sample_cfp(source="cfp.ninja")), "updated")
        self.assertEqual(self.frontmatter()["source"], "cfp.ninja")

    def test_developers_events_beats_cfp_ninja(self) -> None:
        self.assertEqual(cw.upsert(self.data, sample_cfp(source="cfp.ninja")), "new")
        self.assertEqual(cw.upsert(self.data, sample_cfp(source="developers.events")), "updated")
        self.assertEqual(self.frontmatter()["source"], "developers.events")

    def test_open_tech_cfps_fills_gaps_below_adato(self) -> None:
        self.assertEqual(cw.upsert(self.data, sample_cfp(source="adato-tracker")), "new")
        self.assertEqual(cw.upsert(self.data, sample_cfp(source="open-tech-cfps")), "skipped")
        self.assertEqual(self.frontmatter()["source"], "adato-tracker")

    def test_same_source_still_compares_properties(self) -> None:
        self.write_initial()  # source: developers.events
        self.assertEqual(cw.upsert(self.data, sample_cfp(location="Barcelona, Spain")), "updated")


class TestCrossSourceDuplicateByCfpUrl(WriterTestCase):
    """One CFP, two names → two slugs → one note (match on ``cfp_url``).

    Feeds name the same edition differently ("SCaLE" vs "Southern California
    Linux Expo - SCaLE 24x"), so the same-slug priority rule never fires. The
    submission URL identifies the CFP, so the higher-priority source owns it and
    the other source skips.
    """

    def paths(self, *cfps: CFP) -> list[Path]:
        return [cw.note_path(self.data, cfp) for cfp in cfps]

    def test_lower_priority_source_yields_to_a_different_slug(self) -> None:
        dev = sample_cfp(
            name="Southern California Linux Expo - SCaLE 24x",
            source="developers.events",
            cfp_url="https://www.socallinuxexpo.org/scale/24x/cfp",
        )
        confs = sample_cfp(
            name="SCaLE",
            source="confs.tech",
            cfp_url="https://www.socallinuxexpo.org/scale/24x/cfp",
        )
        self.assertEqual(cw.upsert(self.data, dev), "new")

        self.assertEqual(cw.upsert(self.data, confs), "skipped")

        dev_path, confs_path = self.paths(dev, confs)
        self.assertTrue(dev_path.is_file())
        self.assertFalse(confs_path.exists())  # never written; it will be archived

    def test_higher_priority_source_keeps_its_own_note(self) -> None:
        confs = sample_cfp(
            name="SCaLE",
            source="confs.tech",
            cfp_url="https://www.socallinuxexpo.org/scale/24x/cfp",
        )
        dev = sample_cfp(
            name="Southern California Linux Expo - SCaLE 24x",
            source="developers.events",
            cfp_url="https://www.socallinuxexpo.org/scale/24x/cfp",
        )
        self.assertEqual(cw.upsert(self.data, confs), "new")
        self.assertEqual(cw.upsert(self.data, dev), "new")

        dev_path, confs_path = self.paths(dev, confs)
        self.assertTrue(dev_path.is_file())
        self.assertTrue(confs_path.is_file())  # orphan, cleaned up by archive-orphans

    def test_existing_loser_note_is_skipped_not_called_current(self) -> None:
        # Regression: a loser note already on disk matches its own source, so the
        # "unchanged" short-circuit used to fire before the cross-url check and
        # the duplicate survived every run. Build both notes, then re-run the
        # lower-priority source as a fresh process (index rebuilt from disk).
        confs = sample_cfp(
            name="SCaLE",
            source="confs.tech",
            cfp_url="https://www.socallinuxexpo.org/scale/24x/cfp",
        )
        dev = sample_cfp(
            name="Southern California Linux Expo - SCaLE 24x",
            source="developers.events",
            cfp_url="https://www.socallinuxexpo.org/scale/24x/cfp",
        )
        cw.upsert(self.data, confs)   # writes the confs.tech note
        cw.upsert(self.data, dev)     # writes the developers.events note
        cw.reset_cfp_url_index()      # next call rebuilds the index from disk

        self.assertEqual(cw.upsert(self.data, confs), "skipped")

    def test_url_normalisation_ignores_case_and_trailing_slash(self) -> None:
        dev = sample_cfp(
            name="Power Platform Days",
            source="developers.events",
            cfp_url="https://Sessionize.com/powerplatform/",
        )
        confs = sample_cfp(
            name="Power Platform Days Barcelona",
            source="confs.tech",
            cfp_url="https://sessionize.com/powerplatform",
        )
        self.assertEqual(cw.upsert(self.data, dev), "new")
        self.assertEqual(cw.upsert(self.data, confs), "skipped")
        self.assertFalse(self.paths(confs)[0].exists())

    def test_url_normalization_preserves_case_sensitive_paths(self) -> None:
        self.assertNotEqual(
            cw._url_key("https://Sessionize.com/FormABC"),
            cw._url_key("https://sessionize.com/formabc"),
        )

    def test_shared_form_across_distinct_events_is_not_merged(self) -> None:
        # JS Poland / NG Poland / AI Poland share one Google form.
        url = "https://docs.google.com/forms/d/e/ai-poland/viewform"
        js = sample_cfp(name="JS Poland", cfp_url=url)
        ng = sample_cfp(name="NG Poland", cfp_url=url)
        self.assertEqual(cw.upsert(self.data, js), "new")
        self.assertEqual(cw.upsert(self.data, ng), "new")
        for p in self.paths(js, ng):
            self.assertTrue(p.is_file())

    def test_duplicate_notes_on_disk_leave_exactly_one(self) -> None:
        # Regression: two equal-priority notes for one URL must not each yield to
        # the other, or a re-run would archive both and lose the CFP.
        url = "https://app.advocu.com/events/devfest-malta"
        a = sample_cfp(name="DevFest Malta 2026", source="developers.events", cfp_url=url)
        b = sample_cfp(name="DevFest 2026 Malta", source="developers.events", cfp_url=url)
        for r in (a, b):  # seed both, as a buggy/earlier run would have left them
            p = cw.note_path(self.data, r)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(
                f"---\ntype: cfp\nname: {r.name}\nsource: developers.events\n"
                f"cfp_url: {url}\npriority: Unassigned\nstatus: new\nsubmissions: []\n---\n\n## Notes\n\n_Add notes here._\n",
                encoding="utf-8",
            )
        cw.reset_cfp_url_index()  # rebuild the index from what is on disk

        statuses = [cw.upsert(self.data, a), cw.upsert(self.data, b)]

        # Exactly one yields; the loser is left for archive-orphans to move (a
        # skip never deletes, so both files still exist here).
        self.assertEqual(statuses.count("skipped"), 1)

    def test_different_cfp_urls_are_not_merged(self) -> None:
        a = sample_cfp(name="Event A", cfp_url="https://example.com/a/cfp")
        b = sample_cfp(name="Event B", cfp_url="https://example.com/b/cfp")
        self.assertEqual(cw.upsert(self.data, a), "new")
        self.assertEqual(cw.upsert(self.data, b), "new")
        for p in self.paths(a, b):
            self.assertTrue(p.is_file())

    def test_empty_cfp_url_never_matches(self) -> None:
        a = sample_cfp(name="Event A", cfp_url="")
        b = sample_cfp(name="Event B", cfp_url="")
        self.assertEqual(cw.upsert(self.data, a), "new")
        self.assertEqual(cw.upsert(self.data, b), "new")
        for p in self.paths(a, b):
            self.assertTrue(p.is_file())

    def test_equal_priority_converges_to_one(self) -> None:
        # On a priority tie the lower path wins (a deterministic tie-break), so
        # once both notes are on disk exactly one row skips and the loser is left
        # for archive-orphans. (A first, fresh run can write both; the next run
        # converges.)
        first = sample_cfp(name="Event One", source="developers.events",
                           cfp_url="https://example.com/same")
        second = sample_cfp(name="Event One 2027", source="developers.events",
                            cfp_url="https://example.com/same")
        cw.upsert(self.data, first)   # first run writes both
        cw.upsert(self.data, second)
        cw.reset_cfp_url_index()      # next run rebuilds the index from disk

        statuses = [cw.upsert(self.data, first), cw.upsert(self.data, second)]

        self.assertEqual(statuses.count("skipped"), 1)

    def test_same_slug_still_uses_property_compare(self) -> None:
        # Same name → same path: the cross-url rule must not interfere.
        self.write_initial()
        self.assertEqual(self.frontmatter()["source"], "developers.events")


class TestNameCompatibility(unittest.TestCase):
    """The cfp_url match only merges notes whose names look like one conference."""

    def test_same_conference_different_spelling_merges(self) -> None:
        pairs = [
            ("SCaLE", "Southern California Linux Expo - SCaLE 24x"),
            ("Digital Crafts Day", "Digital Crafts Day 2027"),
            ("Umbracokalaset", "Umbracokalaset 2026"),
            ("DevFest Malta 2026", "DevFest 2026 Malta"),
            ("ConFoo Montreal", "Confoo 2027"),
            ("Webdevcon", "Webdevcon"),
        ]
        for a, b in pairs:
            with self.subTest(a=a, b=b):
                self.assertTrue(cw._names_compatible(a, b))

    def test_distinct_events_sharing_a_form_do_not_merge(self) -> None:
        # These all reuse one submission form across separate conferences.
        pairs = [
            ("JS Poland", "NG Poland"),
            ("Apidays Paris", "Apidays London"),
            ("Appdevcon", "Webdevcon"),
            ("Dutch AI Conference", "Webdevcon"),
            ("X-Ops Conference Madrid", "X-Ops Conference Dubai"),
            ("BC Waves Barcelona 2026", "BSides Copenhagen 2026"),
            ("HalfStack Phoenix", "HalfStack Vienna"),
        ]
        for a, b in pairs:
            with self.subTest(a=a, b=b):
                self.assertFalse(cw._names_compatible(a, b))

    def test_missing_name_is_never_compatible(self) -> None:
        self.assertFalse(cw._names_compatible("", "Anything"))
        self.assertFalse(cw._names_compatible("Anything", None))


class TestUpsertCounted(WriterTestCase):
    """``upsert_counted`` drives the per-source ``--manifest`` (orphan detection).

    A ``"skipped"`` row must not record its path as produced: it yielded to
    another note, and claiming the path would keep that loser alive forever.
    """

    def test_new_and_unchanged_rows_are_recorded_as_produced(self) -> None:
        counts: dict = {}
        produced: list = []
        self.assertEqual(
            cw.upsert_counted(self.data, self.row, counts, produced), "new"
        )
        self.assertEqual(
            cw.upsert_counted(self.data, self.row, counts, produced), "unchanged"
        )
        self.assertEqual(counts, {"new": 1, "unchanged": 1})
        self.assertEqual(produced, [self.path, self.path])

    def test_skipped_row_is_not_recorded_as_produced(self) -> None:
        dev = sample_cfp(
            name="Southern California Linux Expo - SCaLE 24x",
            source="developers.events",
            cfp_url="https://www.socallinuxexpo.org/scale/24x/cfp",
        )
        confs = sample_cfp(
            name="SCaLE",
            source="confs.tech",
            cfp_url="https://www.socallinuxexpo.org/scale/24x/cfp",
        )
        counts: dict = {}
        produced: list = []
        cw.upsert_counted(self.data, dev, counts, produced)
        self.assertEqual(cw.upsert_counted(self.data, confs, counts, produced), "skipped")

        self.assertEqual(counts, {"new": 1, "skipped": 1})
        self.assertEqual(produced, [cw.note_path(self.data, dev)])  # confs path absent


class TestBenefits(WriterTestCase):
    """``benefits`` is a writer-owned list, emitted only when the source has any."""

    def test_no_benefits_line_when_source_has_none(self) -> None:
        # Existing sources carry no benefits, so their notes stay byte-identical.
        text = self.write_initial()
        self.assertNotIn("benefits:", text)

    def test_benefits_written_when_present(self) -> None:
        row = sample_cfp(source="cfp.ninja", benefits=["travel", "hotel"])
        self.assertEqual(cw.upsert(self.data, row), "new")
        self.assertIn("benefits: [travel, hotel]", self.path.read_text(encoding="utf-8"))

    def test_benefits_change_triggers_an_update(self) -> None:
        self.assertEqual(cw.upsert(self.data, sample_cfp(source="cfp.ninja", benefits=["travel"])), "new")
        status = cw.upsert(self.data, sample_cfp(source="cfp.ninja", benefits=["travel", "honorarium"]))
        self.assertEqual(status, "updated")
        self.assertIn("benefits: [travel, honorarium]", self.path.read_text(encoding="utf-8"))

    def test_dropping_benefits_removes_the_line(self) -> None:
        self.assertEqual(cw.upsert(self.data, sample_cfp(source="cfp.ninja", benefits=["travel"])), "new")
        status = cw.upsert(self.data, sample_cfp(source="cfp.ninja"))
        self.assertEqual(status, "updated")
        self.assertNotIn("benefits:", self.path.read_text(encoding="utf-8"))

    def test_benefits_are_preserved_by_normalize(self) -> None:
        cw.upsert(self.data, sample_cfp(source="cfp.ninja", benefits=["travel"]))
        self.assertTrue(cw.normalize_file(self.path))
        after = self.path.read_bytes()
        self.assertIn(b"benefits: [travel]", after)
        cw.normalize_file(self.path)
        self.assertEqual(self.path.read_bytes(), after)  # idempotent


class TestLanguages(WriterTestCase):
    """``languages`` is a writer-owned list, emitted only when nonempty.

    Like ``topics``, it is merged cumulatively on refresh: existing values are
    preserved as a prefix and new incoming ones are appended, so a hand-added
    language or one the source dropped/reordered upstream does not trigger a
    rewrite. ``benefits`` is the list field that keeps replace semantics.

    Values are case-folded (``English`` -> ``english``), so a note always
    stores languages lowercase: a capitalization-only upstream change never
    appends, and a pre-existing capitalised note is rewritten lowercase once.
    """

    def test_no_languages_line_when_source_has_none(self) -> None:
        text = self.write_initial()
        self.assertNotIn("languages:", text)

    def test_languages_written_when_present(self) -> None:
        cw.upsert(self.data, sample_cfp(languages=["english"]))
        self.assertIn("languages: [english]", self.path.read_text(encoding="utf-8"))

    def test_languages_change_triggers_an_update(self) -> None:
        self.assertEqual(cw.upsert(self.data, sample_cfp(languages=["english"])), "new")
        self.assertEqual(cw.upsert(self.data, sample_cfp(languages=["english", "french"])), "updated")
        self.assertIn("languages: [english, french]", self.path.read_text(encoding="utf-8"))

    def test_user_added_language_does_not_trigger_a_rewrite(self) -> None:
        self.assertEqual(cw.upsert(self.data, sample_cfp(languages=["english"])), "new")
        self.edit(
            "languages: [english]",
            "languages: [english, spanish]",
        )
        edited = self.path.read_bytes()

        status = cw.upsert(self.data, sample_cfp(languages=["english"]))

        self.assertEqual(status, "unchanged")
        self.assertEqual(self.path.read_bytes(), edited)

    def test_removed_source_language_is_preserved_without_a_rewrite(self) -> None:
        self.assertEqual(
            cw.upsert(self.data, sample_cfp(languages=["english", "spanish"])), "new"
        )
        before = self.path.read_bytes()

        status = cw.upsert(self.data, sample_cfp(languages=["english"]))

        self.assertEqual(status, "unchanged")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(
            self.frontmatter()["languages"], ["english", "spanish"]
        )

    def test_source_language_reordering_does_not_rewrite_or_reorder(self) -> None:
        self.assertEqual(
            cw.upsert(self.data, sample_cfp(languages=["english", "spanish"])), "new"
        )
        before = self.path.read_bytes()

        status = cw.upsert(
            self.data,
            sample_cfp(languages=["spanish", "english"]),
        )

        self.assertEqual(status, "unchanged")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(
            self.frontmatter()["languages"], ["english", "spanish"]
        )

    def test_existing_languages_survive_another_source_update(self) -> None:
        self.assertEqual(
            cw.upsert(self.data, sample_cfp(languages=["english", "spanish"])), "new"
        )
        self.edit(
            "languages: [english, spanish]",
            "languages: [german, english]",
        )

        status = cw.upsert(
            self.data,
            sample_cfp(
                location="Barcelona, Spain",
                languages=["english", "french"],
            ),
        )

        self.assertEqual(status, "updated")
        fm = self.frontmatter()
        self.assertEqual(fm["location"], "Barcelona, Spain")
        self.assertEqual(fm["languages"], ["german", "english", "french"])

    def test_new_language_update_is_a_noop_on_the_next_refresh(self) -> None:
        self.assertEqual(
            cw.upsert(self.data, sample_cfp(languages=["english", "spanish"]), today="2026-11-06"),
            "new",
        )
        incoming = sample_cfp(languages=["english", "spanish", "french"])
        self.assertEqual(cw.upsert(self.data, incoming, today="2026-11-09"), "updated")
        self.assertEqual(self.frontmatter()["updated"], datetime.datetime(2026, 11, 9, 0, 0))
        before = self.path.read_bytes()

        status = cw.upsert(self.data, incoming, today="2026-11-10")

        self.assertEqual(status, "unchanged")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.frontmatter()["updated"], datetime.datetime(2026, 11, 9, 0, 0))

    def test_duplicate_new_incoming_languages_are_appended_once(self) -> None:
        self.assertEqual(
            cw.upsert(self.data, sample_cfp(languages=["english", "spanish"])), "new"
        )

        status = cw.upsert(
            self.data,
            sample_cfp(
                languages=["english", "spanish", "french", "french"]
            ),
        )

        self.assertEqual(status, "updated")
        self.assertEqual(
            self.frontmatter()["languages"],
            ["english", "spanish", "french"],
        )

    def test_languages_are_case_folded_on_write(self) -> None:
        cw.upsert(self.data, sample_cfp(languages=["English", "FRANÇAIS", "Deutsche"]))
        fm = self.frontmatter()
        self.assertEqual(fm["languages"], ["english", "français", "deutsche"])
        self.assertIn(
            "languages: [english, français, deutsche]",
            self.path.read_text(encoding="utf-8"),
        )

    def test_case_variant_language_does_not_rewrite_or_append(self) -> None:
        self.assertEqual(cw.upsert(self.data, sample_cfp(languages=["english"])), "new")
        before = self.path.read_bytes()

        status = cw.upsert(self.data, sample_cfp(languages=["ENGLISH", "English"]))

        self.assertEqual(status, "unchanged")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.frontmatter()["languages"], ["english"])

    def test_capitalised_note_is_case_folded_on_the_next_refresh(self) -> None:
        # A note from before folding (or hand-edited) carries the capitals:
        # it reads as one mismatch, is rewritten lowercase once, then settles.
        self.assertEqual(
            cw.upsert(self.data, sample_cfp(languages=["spanish"]), today="2026-11-06"),
            "new",
        )
        self.assertEqual(self.frontmatter()["updated"], datetime.datetime(2026, 11, 6, 0, 0))
        self.edit("languages: [spanish]", "languages: [Spanish]")

        status = cw.upsert(self.data, sample_cfp(languages=["spanish"]), today="2026-11-09")

        self.assertEqual(status, "updated")
        self.assertEqual(self.frontmatter()["updated"], datetime.datetime(2026, 11, 9, 0, 0))
        self.assertEqual(self.frontmatter()["languages"], ["spanish"])
        self.assertIn("languages: [spanish]", self.path.read_text(encoding="utf-8"))

    def test_capitalised_note_is_case_folded_by_normalize_without_advancing_stamps(
        self,
    ) -> None:
        self.assertEqual(
            cw.upsert(self.data, sample_cfp(languages=["spanish"]), today="2026-11-06"),
            "new",
        )
        self.assertEqual(self.frontmatter()["updated"], datetime.datetime(2026, 11, 6, 0, 0))
        self.edit("languages: [spanish]", "languages: [Spanish]")
        created = self.frontmatter()["created"]

        result = cw.normalize_file(self.path)

        self.assertTrue(result)
        self.assertEqual(self.frontmatter()["languages"], ["spanish"])
        after = self.path.read_bytes()
        # A shape pass is not a data update: stamps are preserved...
        self.assertEqual(self.frontmatter()["created"], created)
        self.assertEqual(self.frontmatter()["updated"], datetime.datetime(2026, 11, 6, 0, 0))
        # ...and the second pass is a no-op.
        cw.normalize_file(self.path)
        self.assertEqual(self.path.read_bytes(), after)

    def test_languages_are_preserved_by_normalize(self) -> None:
        cw.upsert(self.data, sample_cfp(languages=["german"]))
        self.assertTrue(cw.normalize_file(self.path))
        after = self.path.read_bytes()
        self.assertIn(b"languages: [german]", after)
        cw.normalize_file(self.path)
        self.assertEqual(self.path.read_bytes(), after)  # idempotent


class TestBlockLists(WriterTestCase):
    """Block-form lists (what the Obsidian property editor writes) must read back.

    A block-form ``submissions`` was silently reset to ``[]`` on a rewrite before
    this: the reader only understood flow lists, so the items vanished.
    """

    def test_reader_parses_flow_and_block_lists(self) -> None:
        flow = "---\ntopics: [ai, agents]\n---\n\nb\n"
        block = "---\ntopics:\n  - ai\n  - agents\n---\n\nb\n"
        self.assertEqual(cw._read_frontmatter_text(flow)[0]["topics"], ["ai", "agents"])
        self.assertEqual(cw._read_frontmatter_text(block)[0]["topics"], ["ai", "agents"])

    def test_frontmatter_reader_keeps_block_items(self) -> None:
        text = '---\ntype: cfp\nsubmissions:\n  - "[[a]]"\n  - "[[b]]"\n---\n\nbody\n'
        fm, _ = cw._read_frontmatter_text(text)
        self.assertEqual(fm["submissions"], ["[[a]]", "[[b]]"])

    def test_block_submissions_survive_a_rewrite(self) -> None:
        self.write_initial()
        self.edit("submissions: []", 'submissions:\n  - "[[scale-a]]"\n  - "[[scale-b]]"')
        cw.upsert(self.data, sample_cfp(location="Barcelona, Spain"))  # forces a rewrite
        text = self.path.read_text(encoding="utf-8")
        self.assertIn("[[scale-a]]", text)
        self.assertIn("[[scale-b]]", text)
        self.assertEqual(self.frontmatter()["submissions"], ["[[scale-a]]", "[[scale-b]]"])

    def test_block_topics_are_read_semantically(self) -> None:
        self.write_initial()
        self.edit(
            "topics: [microsoft, cloud, automation]",
            "topics:\n  - microsoft\n  - cloud\n  - automation",
        )
        self.assertEqual(cw.upsert(self.data, self.row), "unchanged")  # same values, block form


class TestCountryNormalization(WriterTestCase):
    """The writer canonicalises ``country`` before comparing and writing."""

    def test_full_name_is_written_short(self) -> None:
        cw.upsert(self.data, sample_cfp(country="United Kingdom"))
        self.assertEqual(self.frontmatter()["country"], "UK")

    def test_united_states_becomes_usa(self) -> None:
        cw.upsert(self.data, sample_cfp(country="United States"))
        self.assertEqual(self.frontmatter()["country"], "USA")

    def test_variant_then_canonical_is_unchanged(self) -> None:
        # Two sources disagreeing on the spelling must not cause a rewrite.
        self.assertEqual(cw.upsert(self.data, sample_cfp(country="United Kingdom")), "new")
        self.assertEqual(cw.upsert(self.data, sample_cfp(country="UK")), "unchanged")

    def test_unknown_country_is_left_alone(self) -> None:
        cw.upsert(self.data, sample_cfp(country="Peru"))
        self.assertEqual(self.frontmatter()["country"], "Peru")

    def test_normalize_file_canonicalises_existing_note(self) -> None:
        self.write_initial()
        self.edit("country: Online", "country: United States")
        self.assertTrue(cw.normalize_file(self.path))
        self.assertEqual(self.frontmatter()["country"], "USA")


class TestStripUtm(unittest.TestCase):
    """``strip_utm`` drops per-share Google Analytics tags without touching the rest."""

    def test_removes_a_full_set_of_utm_params(self) -> None:
        url = (
            "https://sessionize.com/swampup?utm_source=a&utm_medium=b"
            "&utm_campaign=c&utm_id=d&utm_term=e&utm_content=f"
        )
        self.assertEqual(cw.strip_utm(url), "https://sessionize.com/swampup")

    def test_keeps_non_utm_params_in_order(self) -> None:
        url = "https://x.com/cfp?utm_source=a&ref=nyc&utm_medium=b&page=2"
        self.assertEqual(cw.strip_utm(url), "https://x.com/cfp?ref=nyc&page=2")

    def test_only_utm_params_drops_the_question_mark(self) -> None:
        self.assertEqual(cw.strip_utm("https://x.com/cfp?utm_source=a"), "https://x.com/cfp")

    def test_url_without_a_query_is_unchanged(self) -> None:
        for url in ("https://x.com/cfp", "https://x.com/cfp#apply", ""):
            with self.subTest(url=url):
                self.assertEqual(cw.strip_utm(url), url)
        self.assertEqual(cw.strip_utm(None), "")

    def test_fragment_is_preserved(self) -> None:
        self.assertEqual(
            cw.strip_utm("https://x.com/cfp?utm_source=a&ref=b#form"),
            "https://x.com/cfp?ref=b#form",
        )

    def test_param_name_is_case_insensitive(self) -> None:
        self.assertEqual(cw.strip_utm("https://x.com/cfp?UTM_SOURCE=a"), "https://x.com/cfp")
        self.assertEqual(cw.strip_utm("https://x.com/cfp?Utm_Campaign=b"), "https://x.com/cfp")

    def test_only_params_starting_with_utm_are_dropped(self) -> None:
        url = "https://x.com/cfp?myutm_source=a&utmx=1&ref=utm_source"
        self.assertEqual(cw.strip_utm(url), url)  # key must start with utm_, value is irrelevant

    def test_no_re_encoding_of_kept_params(self) -> None:
        # A raw-string edit: percent-encoding and '+' in values survive verbatim.
        url = "https://x.com/cfp?utm_source=a&q=a%20b%2Cc&r=a+b"
        self.assertEqual(cw.strip_utm(url), "https://x.com/cfp?q=a%20b%2Cc&r=a+b")


class TestCfpUrlUtmStripping(WriterTestCase):
    """The writer strips UTM tags from ``cfp_url`` before comparing and writing."""

    def test_written_url_has_no_utm(self) -> None:
        row = sample_cfp(cfp_url="https://sessionize.com/x?utm_source=a&utm_medium=b")
        self.assertEqual(cw.upsert(self.data, row), "new")
        self.assertEqual(self.frontmatter()["cfp_url"], "https://sessionize.com/x")

    def test_existing_note_with_utm_is_cleaned_on_refresh(self) -> None:
        self.write_initial()
        self.edit(
            "cfp_url: https://sessionize.com/power-platform-days-barcelona-2026/",
            "cfp_url: https://sessionize.com/power-platform-days-barcelona-2026/?utm_source=news",
        )

        status = cw.upsert(self.data, self.row)

        self.assertEqual(status, "updated")
        self.assertEqual(
            self.frontmatter()["cfp_url"],
            "https://sessionize.com/power-platform-days-barcelona-2026/",
        )

    def test_utm_does_not_defeat_cross_source_url_match(self) -> None:
        # developers.events carries the CFP with a UTM tag, confs.tech without:
        # they must still match on the URL, so the lower-priority source skips.
        dev = sample_cfp(
            name="SCaLE",
            source="developers.events",
            cfp_url="https://www.socallinuxexpo.org/scale/24x/cfp?utm_source=dev-events",
        )
        confs = sample_cfp(
            name="Southern California Linux Expo - SCaLE 24x",
            source="confs.tech",
            cfp_url="https://www.socallinuxexpo.org/scale/24x/cfp",
        )
        self.assertEqual(cw.upsert(self.data, dev), "new")
        self.assertEqual(cw.upsert(self.data, confs), "skipped")

    def test_normalize_strips_utm_from_an_existing_note(self) -> None:
        self.write_initial()
        self.edit(
            "cfp_url: https://sessionize.com/power-platform-days-barcelona-2026/",
            "cfp_url: https://sessionize.com/power-platform-days-barcelona-2026/?utm_campaign=x",
        )
        self.assertTrue(cw.normalize_file(self.path))
        self.assertEqual(
            self.frontmatter()["cfp_url"],
            "https://sessionize.com/power-platform-days-barcelona-2026/",
        )


class TestEventUrlUtmStripping(WriterTestCase):
    """The writer strips UTM tags from ``event_url`` too."""

    def test_written_event_url_has_no_utm(self) -> None:
        row = sample_cfp(event_url="https://powerplatform.com/?utm_source=dev-events&utm_medium=link")
        self.assertEqual(cw.upsert(self.data, row), "new")
        self.assertEqual(self.frontmatter()["event_url"], "https://powerplatform.com/")

    def test_utm_in_event_url_is_a_no_op_on_rerun(self) -> None:
        # The row's tags are stripped before compare, so a tag never forces a rewrite.
        row = sample_cfp(event_url="https://powerplatform.com/?utm_source=a")
        self.assertEqual(cw.upsert(self.data, row), "new")
        self.assertEqual(cw.upsert(self.data, row), "unchanged")

    def test_existing_note_with_utm_is_cleaned_on_refresh(self) -> None:
        self.write_initial()
        self.edit(
            "event_url: https://powerplatform.com",
            "event_url: https://powerplatform.com?utm_campaign=spring",
        )

        self.assertEqual(cw.upsert(self.data, self.row), "updated")
        self.assertEqual(self.frontmatter()["event_url"], "https://powerplatform.com")

    def test_normalize_strips_utm_from_an_existing_note(self) -> None:
        self.write_initial()
        self.edit(
            "event_url: https://powerplatform.com",
            "event_url: https://powerplatform.com?utm_campaign=spring",
        )
        self.assertTrue(cw.normalize_file(self.path))
        self.assertEqual(self.frontmatter()["event_url"], "https://powerplatform.com")


class TestSubmissionsList(WriterTestCase):
    """``submissions`` replaced the scalar ``submission`` and is a list."""

    def test_new_note_has_an_empty_submissions_list(self) -> None:
        self.write_initial()
        self.assertIn("submissions: []", self.path.read_text(encoding="utf-8"))

    def test_submissions_list_round_trips_and_is_unchanged_on_rerun(self) -> None:
        self.write_initial()
        self.edit("submissions: []", 'submissions: ["[[a]]", "[[b-c]]"]')
        updated = sample_cfp(location="Barcelona, Spain")
        cw.upsert(self.data, updated)
        self.assertEqual(self.frontmatter()["submissions"], ["[[a]]", "[[b-c]]"])
        self.assertEqual(cw.upsert(self.data, updated), "unchanged")

    def test_legacy_scalar_submission_survives_a_source_update(self) -> None:
        # A pre-rename note must keep its value when the source rewrites the note.
        self.write_initial()
        self.edit("submissions: []", 'submission: "[[legacy]]"')
        cw.upsert(self.data, sample_cfp(location="Barcelona, Spain"))
        text = self.path.read_text(encoding="utf-8")
        self.assertIn('submissions: ["[[legacy]]"]', text)
        self.assertNotIn("submission:", text)

    def test_legacy_scalar_submission_migrates_on_normalize(self) -> None:
        self.write_initial()
        self.edit("submissions: []", 'submission: "[[legacy]]"')
        self.assertTrue(cw.normalize_file(self.path))
        text = self.path.read_text(encoding="utf-8")
        self.assertIn('submissions: ["[[legacy]]"]', text)
        self.assertNotIn("submission:", text)


class TestSummaryLine(WriterTestCase):
    def test_summary_line_round_trips_through_regex(self) -> None:
        line = cw.summary_line("manual input", 5, 1, 2, 2)
        m = cw.SUMMARY_RE.match(line)
        self.assertIsNotNone(m)
        self.assertEqual(
            m.groupdict(),
            {"source": "manual input", "found": "5", "new": "1", "updated": "2", "unchanged": "2"},
        )


class TestFrontmatterParsing(WriterTestCase):
    """Frontmatter is read with PyYAML, so YAML types are normalised explicitly."""

    def test_date_is_typed_by_yaml_and_normalised(self) -> None:
        fm, _ = cw._read_frontmatter_text("---\ncfp_close: 2026-11-01\n---\n\nb\n")
        self.assertEqual(fm["cfp_close"], datetime.date(2026, 11, 1))  # YAML typed it
        self.assertEqual(cw._as_str(fm["cfp_close"]), "2026-11-01")

    def test_bool_is_read(self) -> None:
        fm, _ = cw._read_frontmatter_text("---\nflag: true\n---\n\nb\n")
        self.assertTrue(cw._as_bool(fm["flag"]))

    def test_missing_key_is_treated_as_absent(self) -> None:
        fm, _ = cw._read_frontmatter_text("---\ntype: cfp\n---\n\nb\n")
        self.assertEqual(cw._as_list(fm.get("topics")), [])
        self.assertEqual(cw._as_str(fm.get("country")), "")

    def test_invalid_yaml_raises(self) -> None:
        with self.assertRaises(cw.FrontmatterError):
            cw._read_frontmatter_text("---\ntype: cfp\nname: [unclosed\n---\n\nb\n")

    def test_upsert_leaves_an_unparseable_note_untouched(self) -> None:
        self.write_initial()
        self.path.write_text("---\nname: [unclosed\n---\n\nbody\n", encoding="utf-8")
        before = self.path.read_bytes()
        with contextlib.redirect_stderr(io.StringIO()):  # the warning is expected
            status = cw.upsert(self.data, self.row)
        self.assertEqual(status, "skipped")
        self.assertEqual(self.path.read_bytes(), before)


class TestYamlScalarQuoting(WriterTestCase):
    """A plain value that YAML would retype must be quoted and stay a string."""

    def test_number_like_topic_stays_a_string(self) -> None:
        # The real case: "Vancouver Microsoft 365 Summit" tags itself ``365``.
        row = sample_cfp(topics=["microsoft", "365", "summit"])
        cw.upsert(self.data, row)
        text = self.path.read_text(encoding="utf-8")
        self.assertIn('topics: [microsoft, "365", summit]', text)
        topics = self.frontmatter()["topics"]
        self.assertEqual(topics, ["microsoft", "365", "summit"])
        self.assertTrue(all(isinstance(t, str) for t in topics))

    def test_quoted_number_like_topic_is_unchanged_on_refresh(self) -> None:
        row = sample_cfp(topics=["microsoft", "365", "summit"])
        cw.upsert(self.data, row)
        mtime = self.path.stat().st_mtime_ns
        self.assertEqual(cw.upsert(self.data, row), "unchanged")
        self.assertEqual(self.path.stat().st_mtime_ns, mtime)

    def test_yaml_retyped_scalars_are_quoted(self) -> None:
        for value, expected in [
            ("365", '"365"'),
            ("2026", '"2026"'),
            ("1.0", '"1.0"'),
            ("1:30", '"1:30"'),  # YAML 1.1 sexagesimal -> 90
            ("yes", '"yes"'),
            ("on", '"on"'),
            ("null", '"null"'),
            ("~", '"~"'),
        ]:
            with self.subTest(value=value):
                self.assertEqual(cw._yaml_str(value), expected)

    def test_plain_strings_stay_unquoted(self) -> None:
        for value in ["microsoft", "365 days", "Power 365 Summit", "AI.2026", "v1.0.0"]:
            with self.subTest(value=value):
                self.assertEqual(cw._yaml_str(value), value)

    def test_control_characters_are_escaped_and_round_trip(self) -> None:
        row = sample_cfp(location="\u00c3\u0085rhus")
        cw.upsert(self.data, row)
        path = cw.note_path(self.data, row)
        text = path.read_text(encoding="utf-8")
        self.assertIn('location: "\\u00c3\\u0085rhus"', text)
        fm, _ = cw._read_frontmatter(path)
        self.assertEqual(fm["location"], "\u00c3\u0085rhus")

    def test_iso_dates_stay_unquoted(self) -> None:
        # Obsidian maps the unquoted form to a date property; quoting it would
        # turn event_date/cfp_close/created/updated into text.
        row = sample_cfp(topics=["365"])
        cw.upsert(self.data, row)
        text = self.path.read_text(encoding="utf-8")
        self.assertIn("event_date: 2026-12-19", text)
        self.assertIn("cfp_close: 2026-11-30", text)
        self.assertNotIn('event_date: "', text)
        self.assertNotIn('cfp_close: "', text)
        self.assertNotIn('created: "', text)
        self.assertNotIn('updated: "', text)

    def test_number_like_name_is_quoted_and_round_trips(self) -> None:
        row = sample_cfp(name="2026", topics=[])
        cw.upsert(self.data, row)
        path = cw.note_path(self.data, row)
        text = path.read_text(encoding="utf-8")
        self.assertIn('event_name: "2026"', text)
        fm, _ = cw._read_frontmatter(path)
        self.assertEqual(fm["event_name"], "2026")


class TestMetadataSafety(WriterTestCase):
    def test_extra_yaml_preserves_indentless_lists_blank_lines_and_quoted_keys(self) -> None:
        self.write_initial()
        text = self.path.read_text(encoding="utf-8")
        extra = (
            'tags:\n'
            '- ai\n'
            '- speaking\n'
            'contact:\n'
            '  description: |\n'
            '    First paragraph.\n'
            '\n'
            '    Second paragraph.\n'
            '  slack: "@sujee"\n'
            '"quoted key": retained\n'
        )
        self.path.write_text(text.replace("---\n\n## Notes", extra + "---\n\n## Notes"), encoding="utf-8")

        self.assertTrue(cw.normalize_file(self.path))
        fm, body = cw._read_frontmatter(self.path)
        self.assertEqual(fm["tags"], ["ai", "speaking"])
        self.assertEqual(fm["quoted key"], "retained")
        self.assertEqual(fm["contact"]["slack"], "@sujee")
        self.assertIn("First paragraph.\n\nSecond paragraph.", fm["contact"]["description"])

    def test_normalize_ignores_non_cfp_markdown_byte_for_byte(self) -> None:
        self.write_initial()
        self.path.write_text(
            "---\ntype: project\nname: Vault project\n---\n\nProject body.\n",
            encoding="utf-8",
        )
        before = self.path.read_bytes()
        self.assertFalse(cw.normalize_file(self.path))
        self.assertEqual(self.path.read_bytes(), before)

    def test_legacy_frontmatter_notes_move_to_body(self) -> None:
        self.write_initial()
        text = self.path.read_text(encoding="utf-8").replace(
            "type: cfp\n", "type: cfp\nnotes: Remember the deadline.\n", 1
        )
        self.path.write_text(text, encoding="utf-8")

        self.assertTrue(cw.normalize_file(self.path))
        fm, body = cw._read_frontmatter(self.path)
        self.assertNotIn("notes", fm)
        self.assertIn("Remember the deadline.", body)

    def test_iso_shaped_strings_are_not_yaml_dates(self) -> None:
        row = sample_cfp(name="2026-01-02", topics=["2027-03-04"])
        path = cw.note_path(self.data, row)
        cw.upsert(self.data, row)
        fm, _ = cw._read_frontmatter(path)
        self.assertEqual(fm["event_name"], "2026-01-02")
        self.assertEqual(fm["topics"], ["2027-03-04"])
        self.assertIsInstance(fm["event_date"], datetime.date)


class TestCfpTemplate(unittest.TestCase):
    """The CFP template must match what the writer emits.

    A hand-created CFP note is interchangeable with a generated one only while the
    two shapes agree. The tests read ``obsidian/templates/cfp-template.md`` and,
    through the ``cfps`` symlink, the vault's ``templates/cfp-template.md``.
    They skip a template that is absent, so the suite still runs standalone.
    """

    SEARCH_PARENTS = (
        *ROOT.parents,
        *(ROOT / "cfps").resolve().parents,
    )
    TEMPLATE = next(
        (
            base / "templates" / "cfp-template.md"
            for base in (ROOT / "obsidian", *SEARCH_PARENTS)
            if (base / "templates" / "cfp-template.md").is_file()
        ),
        None,
    )
    REQUIRED = {
        "type", "event_name", "event_date", "location", "country", "cfp_close",
        "topics", "event_url", "cfp_url", "source", "priority", "status",
        "submissions", "created", "updated",
    }

    # ``event_type`` is inferred and back-filled, so older hand templates may
    # legitimately omit it until the note's next refresh/normalization. The
    # optional research notes and ``curated_fields`` are user-owned opt-ins.
    OPTIONAL = {
        "benefits",
        "languages",
        "event_type",
        "curated_fields",
        "priority_reason",
        "evaluated_by",
        "evaluated_date",
    }

    @unittest.skipUnless(TEMPLATE, "templates/cfp-template.md not found")
    def test_template_keys_match_a_generated_note(self) -> None:
        fm, _ = cw._read_frontmatter(self.TEMPLATE)
        keys = set(fm)
        self.assertTrue(self.REQUIRED <= keys, f"missing: {self.REQUIRED - keys}")
        self.assertTrue(keys <= self.REQUIRED | self.OPTIONAL, f"unknown: {keys - self.REQUIRED - self.OPTIONAL}")

    def _templates(self) -> list[Path]:
        """Every available CFP template, repo copy first."""
        vault_cfps = (ROOT / "cfps").resolve()
        candidates = (
            ROOT / "obsidian" / "templates" / "cfp-template.md",
            vault_cfps.parent / "templates" / "cfp-template.md",
            vault_cfps.parent.parent / "templates" / "cfp-template.md",
        )
        found = []
        for candidate in candidates:
            if candidate.is_file() and candidate not in found:
                found.append(candidate)
        return found

    def test_generated_note_matches_the_cfp_template_format(self) -> None:
        """A new note carries the template's keys, order, and research defaults."""
        templates = self._templates()
        self.assertTrue(templates, "no cfp-template.md found")

        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            cw.reset_cfp_url_index()
            cfp = sample_cfp()
            self.assertEqual(cw.upsert(data, cfp, today="2026-11-06"), "new")
            generated, body = cw._read_frontmatter(cw.note_path(data, cfp))

        self.assertEqual(generated["priority"], "Unassigned")
        self.assertEqual(generated["status"], "new")
        self.assertNotIn("shortlist", generated)
        self.assertNotIn("dismissed", generated)
        self.assertIn("## Notes", body)

        generated_keys = list(generated)
        for template in templates:
            with self.subTest(template=str(template)):
                template_fm, _ = cw._read_frontmatter(template)
                template_keys = list(template_fm)
                unknown = set(generated_keys) - set(template_keys)
                self.assertEqual(unknown, set(), f"keys not in the template: {unknown}")
                # Same relative order: filter the template to the emitted keys.
                self.assertEqual(
                    generated_keys,
                    [key for key in template_keys if key in set(generated_keys)],
                )
                self.assertEqual(template_fm["priority"], "Unassigned")
                self.assertEqual(template_fm["status"], "new")


class SetPropertyTestCase(unittest.TestCase):
    """``set_property`` — the registry-driven tagger's one-key writer."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data = Path(self._tmp.name)
        cw.reset_cfp_url_index()
        self.path = self.data / "2026" / "2026-11-30_power-platform-days-barcelona-2026.md"
        cw.upsert(self.data, sample_cfp(), today="2026-11-01")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_inserts_a_new_property_before_the_closing_block(self) -> None:
        self.assertEqual(cw.set_property(self.path, "tier", 1), "updated")
        text = self.path.read_text(encoding="utf-8")
        self.assertIn("\ntier: 1\n---\n", text)
        fm, _ = cw._read_frontmatter(self.path)
        self.assertEqual(fm["tier"], 1)

    def test_is_idempotent(self) -> None:
        cw.set_property(self.path, "tier", 2)
        before = self.path.read_text(encoding="utf-8")
        self.assertEqual(cw.set_property(self.path, "tier", 2), "unchanged")
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)

    def test_replaces_without_duplicating(self) -> None:
        cw.set_property(self.path, "tier", 3)
        self.assertEqual(cw.set_property(self.path, "tier", 1), "updated")
        text = self.path.read_text(encoding="utf-8")
        self.assertEqual(text.count("tier:"), 1)
        self.assertEqual(cw._read_frontmatter(self.path)[0]["tier"], 1)

    def test_does_not_touch_anything_else(self) -> None:
        text = self.path.read_text(encoding="utf-8")
        before, _ = cw._read_frontmatter(self.path)
        self.path.write_text(
            text.replace("_Add notes here._", "Great audience. **Submit this.**"),
            encoding="utf-8",
        )
        cw.set_property(self.path, "tier", 2)
        afters = self.path.read_text(encoding="utf-8")
        fm, body = cw._read_frontmatter(self.path)
        self.assertIn("Great audience. **Submit this.**", body)
        self.assertEqual(fm["status"], "new")
        # Stamps track source rewrites, not curation.
        self.assertEqual(cw._as_str(fm["created"]), cw._as_str(before["created"]))
        self.assertEqual(cw._as_str(fm["updated"]), "2026-11-01T00:00:00")
        self.assertIn("tier: 2", afters)

    def test_writer_preserves_the_property_on_a_later_refresh(self) -> None:
        cw.set_property(self.path, "tier", 1)
        # An unchanged refresh rewrites nothing and keeps the tier.
        self.assertEqual(cw.upsert(self.data, sample_cfp(), today="2026-11-02"), "unchanged")
        self.assertEqual(cw._read_frontmatter(self.path)[0]["tier"], 1)
        # A real source change rewrites the note; the tier survives and `updated`
        # advances.
        changed = sample_cfp(location="Barcelona")
        self.assertEqual(cw.upsert(self.data, changed, today="2026-11-02"), "updated")
        fm, _ = cw._read_frontmatter(self.path)
        self.assertEqual(fm["tier"], 1)
        self.assertEqual(fm["location"], "Barcelona")
        self.assertEqual(cw._as_str(fm["updated"]), "2026-11-02T00:00:00")

    def test_updated_stamp_is_not_advanced_by_curation(self) -> None:
        cw.set_property(self.path, "tier", 3)
        fm, _ = cw._read_frontmatter(self.path)
        self.assertEqual(cw._as_str(fm["updated"]), "2026-11-01T00:00:00")

    def test_unparseable_frontmatter_raises(self) -> None:
        bad = self.data / "bad.md"
        bad.write_text("---\ntier: [unclosed\n---\n\n## Notes\n", encoding="utf-8")
        with self.assertRaises(cw.FrontmatterError):
            cw.set_property(bad, "tier", 1)
        self.assertIn("[unclosed", bad.read_text(encoding="utf-8"))  # untouched

    def test_file_without_frontmatter_is_left_alone(self) -> None:
        plain = self.data / "plain.md"
        plain.write_text("just text\n", encoding="utf-8")
        self.assertEqual(cw.set_property(plain, "tier", 1), "unchanged")
        self.assertEqual(plain.read_text(encoding="utf-8"), "just text\n")

    def test_string_values_stay_safely_quoted(self) -> None:
        cw.set_property(self.path, "note", "Agentics Day: MCP + Agents")
        fm, _ = cw._read_frontmatter(self.path)
        self.assertEqual(fm["note"], "Agentics Day: MCP + Agents")


if __name__ == "__main__":
    unittest.main(verbosity=2)
