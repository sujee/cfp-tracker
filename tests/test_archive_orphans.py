#!/usr/bin/env python3
"""Tests for src/archive-orphans.py — moving notes no source produces any more.

Run from the project folder:

    python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import datetime
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


arch = load_module(ROOT / "src" / "archive-orphans.py", "arch")


class ArchiveTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data = Path(self._tmp.name) / "data"
        self.archive = Path(self._tmp.name) / "archived"
        self.data.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def note(self, rel: str, text: str = "---\ntype: cfp\nname: X\n---\n\n## Notes\n\n") -> str:
        p = self.data / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return rel


class TestFindOrphans(ArchiveTestCase):
    def test_orphans_are_on_disk_minus_produced(self) -> None:
        self.note("2026/a.md")
        self.note("2026/b.md")
        self.note("2027/c.md")
        orphans = arch.find_orphans(self.data, {"2026/a.md", "2027/c.md"})
        self.assertEqual(orphans, ["2026/b.md"])

    def test_nothing_produced_means_everything_is_an_orphan(self) -> None:
        self.note("2026/a.md")
        self.note("2027/b.md")
        self.assertEqual(arch.find_orphans(self.data, set()), ["2026/a.md", "2027/b.md"])

    def test_skip_source_leaves_a_deliberately_skipped_source_alone(self) -> None:
        # A source disabled in config.INPUT_SOURCES was never asked to produce its
        # notes this run; those notes are un-produced by choice, not dropped
        # upstream, so they must stay in cfps/data/.
        self.note("2026/a.md", "---\ntype: cfp\nsource: open-tech-cfps\n---\n\n## Notes\n")
        self.note("2026/b.md", "---\ntype: cfp\nsource: developers.events\n---\n\n## Notes\n")
        orphans = arch.find_orphans(self.data, set(), skip_sources=["open-tech-cfps"])
        self.assertEqual(orphans, ["2026/b.md"])

    def test_skip_source_default_changes_nothing(self) -> None:
        self.note("2026/a.md")
        self.assertEqual(arch.find_orphans(self.data, set()), ["2026/a.md"])
        self.assertEqual(arch.find_orphans(self.data, set(), skip_sources=[]), ["2026/a.md"])

    def test_skip_source_ignores_empty_and_unknown_values(self) -> None:
        self.note("2026/a.md", "---\ntype: cfp\nsource: manual\n---\n\n## Notes\n")
        self.assertEqual(arch.find_orphans(self.data, set(), skip_sources=["", None]), ["2026/a.md"])
        self.assertEqual(arch.find_orphans(self.data, set(), skip_sources=["manual"]), [])

    def test_archive_orphans_moves_only_unskipped_notes(self) -> None:
        self.note("2026/a.md", "---\ntype: cfp\nsource: open-tech-cfps\n---\n\n## Notes\n")
        self.note("2026/b.md", "---\ntype: cfp\nsource: manual\n---\n\n## Notes\n")
        moved = arch.archive_orphans(self.data, self.archive, set(), skip_sources=["open-tech-cfps"])
        self.assertEqual(moved, ["2026/b.md"])
        self.assertTrue((self.data / "2026/a.md").is_file())
        self.assertFalse((self.data / "2026/b.md").is_file())
        self.assertTrue((self.archive / "2026/b.md").is_file())

    def test_rolling_window_keeps_eligible_orphans_on_or_after_cutoff(self) -> None:
        for rel, close in (
            ("2026/boundary.md", "2026-08-17"),
            ("2026/recent.md", "2026-11-01"),
            ("2026/old.md", "2026-08-16"),
        ):
            self.note(
                rel,
                f"---\ntype: cfp\nevent_name: Example Conference\n"
                f"event_type: conference\ncfp_close: {close}\n---\n\n## Notes\n",
            )

        moved = arch.find_orphans(self.data, set(), retain_after="2026-08-17")

        self.assertEqual(moved, ["2026/old.md"])

    def test_rolling_window_does_not_override_exclusions(self) -> None:
        import config
        from unittest import mock

        notes = {
            "2026/name.md": ("Ignored Conference", "conference", "ai"),
            "2026/type.md": ("Community Meetup", "meetup", "ai"),
            "2026/topic.md": ("Security Conference", "conference", "blocked-topic"),
            "2026/eligible.md": ("Eligible Conference", "conference", "ai"),
        }
        for rel, (name, event_type, topic) in notes.items():
            self.note(
                rel,
                f"---\ntype: cfp\nevent_name: {name}\nevent_type: {event_type}\n"
                f"cfp_close: 2026-11-01\ntopics: [{topic}]\n---\n\n## Notes\n",
            )
        with (
            mock.patch.object(config, "IGNORE_NAMES", ["ignored"]),
            mock.patch.object(config, "IGNORE_TOPICS", ["blocked-topic"]),
            mock.patch.object(config, "EVENT_TYPES", ["conference"]),
        ):
            moved = arch.find_orphans(self.data, set(), retain_after="2026-08-17")
        self.assertEqual(moved, ["2026/name.md", "2026/topic.md", "2026/type.md"])

    def test_rolling_window_does_not_protect_merged_duplicate(self) -> None:
        self.note(
            "2026/duplicate.md",
            "---\ntype: cfp\nevent_name: Example Conference\ncfp_close: 2026-11-01\n---\n",
        )
        moved = arch.find_orphans(
            self.data, set(), superseded={"2026/duplicate.md"}, retain_after="2026-08-17"
        )
        self.assertEqual(moved, ["2026/duplicate.md"])

    def test_rolling_window_checks_identity_against_current_notes(self) -> None:
        current = (
            "---\ntype: cfp\nevent_name: Example Conference\nevent_date: 2027-01-01\n"
            "event_url: https://example.test\ncfp_url: https://example.test/cfp\n"
            "cfp_close: 2026-11-22\n---\n"
        )
        old = (
            "---\ntype: cfp\nevent_name: Example Conference\nevent_date: 2027-01-01\n"
            "event_url: https://example.test\ncfp_url: https://example.test/cfp\n"
            "cfp_close: 2026-11-01\n---\n"
        )
        self.note("2026/current.md", current)
        self.note("2026/old.md", old)
        moved = arch.find_orphans(
            self.data, {"2026/current.md"}, retain_after="2026-08-17"
        )
        self.assertEqual(moved, ["2026/old.md"])

    def test_rolling_window_event_page_fallback_detects_changed_cfp_url(self) -> None:
        current = (
            "---\ntype: cfp\nevent_name: Example Conference 2027\nevent_date: 2027-01-01\n"
            "event_url: https://example.test\ncfp_url: https://example.test/new-cfp\n"
            "cfp_close: 2026-11-22\n---\n"
        )
        old = (
            "---\ntype: cfp\nevent_name: Example Conference\nevent_date: 2027-01-01\n"
            "event_url: https://example.test\ncfp_url: https://example.test/old-cfp\n"
            "cfp_close: 2026-11-01\n---\n"
        )
        self.note("2026/current.md", current)
        self.note("2026/old.md", old)
        moved = arch.find_orphans(
            self.data, {"2026/current.md"}, retain_after="2026-08-17"
        )
        self.assertEqual(moved, ["2026/old.md"])

    def test_event_page_fallback_does_not_merge_a_suffix_edition(self) -> None:
        current = (
            "---\ntype: cfp\nevent_name: Example Conference Workshop\nevent_date: 2027-01-01\n"
            "event_url: https://example.test\ncfp_url: https://example.test/workshop-cfp\n"
            "cfp_close: 2026-11-22\n---\n"
        )
        main_event = (
            "---\ntype: cfp\nevent_name: Example Conference\nevent_date: 2027-01-01\n"
            "event_url: https://example.test\ncfp_url: https://example.test/main-cfp\n"
            "cfp_close: 2026-11-01\n---\n"
        )
        self.note("2026/current.md", current)
        self.note("2026/main-event.md", main_event)
        moved = arch.find_orphans(
            self.data, {"2026/current.md"}, retain_after="2026-08-17"
        )
        self.assertFalse(moved)
        self.assertTrue((self.data / "2026/main-event.md").is_file())

    def test_event_page_fallback_does_not_match_placeholder_dates(self) -> None:
        current = self.note(
            "2026/current.md",
            "---\ntype: cfp\nevent_name: Example Conference\nevent_date: TBA\n"
            "event_url: https://example.test\ncfp_url: https://example.test/new-cfp\n"
            "cfp_close: 2026-11-22\n---\n",
        )
        self.note(
            "2026/old.md",
            "---\ntype: cfp\nevent_name: Example Conference\nevent_date: TBA\n"
            "event_url: https://example.test\ncfp_url: https://example.test/old-cfp\n"
            "cfp_close: 2026-11-01\n---\n",
        )
        moved = arch.find_orphans(
            self.data, {current}, retain_after="2026-08-17"
        )
        self.assertFalse(moved)

    def test_no_retention_date_archives_even_a_future_orphan(self) -> None:
        self.note(
            "2026/future.md",
            "---\ntype: cfp\nevent_name: Future Conference\ncfp_close: 2027-01-01\n---\n",
        )
        moved = arch.find_orphans(self.data, set())
        self.assertEqual(moved, ["2026/future.md"])

    def test_non_iso_close_does_not_receive_rolling_window_protection(self) -> None:
        self.note(
            "2026/unstated.md",
            "---\ntype: cfp\nevent_name: Example Conference\ncfp_close: Unstated\n---\n",
        )
        moved = arch.find_orphans(self.data, set(), retain_after="2026-08-17")
        self.assertEqual(moved, ["2026/unstated.md"])

    def test_non_cfp_note_is_left_alone(self) -> None:
        self.note("2026/a.md")
        self.note("2026/readme.md", "# just a note\n\nno frontmatter\n")
        self.note("2026/other.md", "---\ntype: project\nname: X\n---\n")
        self.assertEqual(arch.find_orphans(self.data, set()), ["2026/a.md"])


class TestManualChanges(ArchiveTestCase):
    def test_user_curation_is_not_archived(self) -> None:
        notes = {
            "2026/shortlisted.md": "---\ntype: cfp\nstatus: shortlisted\n---\n\n## Notes\n",
            "2026/legacy-shortlist.md": "---\ntype: cfp\nshortlist: true\n---\n\n## Notes\n",
            "2026/submitted.md": '---\ntype: cfp\nsubmissions: ["[[My talk]]"]\n---\n\n## Notes\n',
            "2026/body-notes.md": "---\ntype: cfp\n---\n\n## Notes\n\nBring the demo.\n",
            "2026/custom-field.md": "---\ntype: cfp\npriority_reason: strong lineup\n---\n\n## Notes\n",
        }
        for rel, text in notes.items():
            self.note(rel, text)

        moved = arch.archive_orphans(self.data, self.archive, set())

        self.assertEqual(moved, [])
        for rel in notes:
            self.assertTrue((self.data / rel).is_file())
            self.assertFalse((self.archive / rel).exists())

    def test_default_curation_values_do_not_block_archiving(self) -> None:
        self.note(
            "2026/untouched.md",
            "---\ntype: cfp\npriority: Unassigned\nstatus: new\n"
            "submissions: []\n---\n\n## Notes\n\n_Add notes here._\n",
        )
        self.assertEqual(arch.find_orphans(self.data, set()), ["2026/untouched.md"])

    def test_dismissed_note_can_be_archived(self) -> None:
        self.note("2026/dismissed.md", "---\ntype: cfp\nstatus: dismissed\n---\n\n## Notes\n")
        moved = arch.archive_orphans(self.data, self.archive, set())
        self.assertEqual(moved, ["2026/dismissed.md"])
        self.assertTrue((self.archive / "2026/dismissed.md").is_file())

    def test_registry_tier_alone_does_not_block_archiving(self) -> None:
        self.note("2026/tiered.md", "---\ntype: cfp\ntier: 1\n---\n\n## Notes\n")
        self.assertEqual(arch.find_orphans(self.data, set()), ["2026/tiered.md"])

    def test_conflict_only_note_is_archived(self) -> None:
        # ``## Conflict`` is writer-owned and regenerated on every rewrite, so a
        # note whose only extra content is a generated conflict is not curated.
        self.note(
            "2026/conflicted.md",
            "---\ntype: cfp\nconflict: true\n---\n\n"
            "## Conflict\n\n- location: kept `New York, USA`, source says `—`\n\n"
            "## Notes\n\n_Add notes here._\n",
        )
        self.assertEqual(arch.find_orphans(self.data, set()), ["2026/conflicted.md"])

    def test_conflict_section_does_not_hide_body_notes(self) -> None:
        self.note(
            "2026/noted.md",
            "---\ntype: cfp\nconflict: true\n---\n\n"
            "## Conflict\n\n- location: kept `New York, USA`, source says `—`\n\n"
            "## Notes\n\nBring the demo.\n",
        )
        self.assertEqual(arch.find_orphans(self.data, set()), [])

    def test_curated_fields_alone_still_blocks_archiving(self) -> None:
        self.note(
            "2026/curated.md",
            "---\ntype: cfp\ncurated_fields: [location]\n---\n\n## Notes\n",
        )
        self.assertEqual(arch.find_orphans(self.data, set()), [])


class TestArchiveOrphans(ArchiveTestCase):
    def test_moves_orphan_and_leaves_produced(self) -> None:
        self.note("2026/keep.md")
        self.note("2026/drop.md", "---\ntype: cfp\nname: Drop\n---\n\n## Notes\n\n")

        moved = arch.archive_orphans(self.data, self.archive, {"2026/keep.md"})

        self.assertEqual(moved, ["2026/drop.md"])
        self.assertTrue((self.data / "2026/keep.md").is_file())
        self.assertFalse((self.data / "2026/drop.md").exists())
        dst = self.archive / "2026/drop.md"
        self.assertTrue(dst.is_file())

    def test_move_is_byte_identical_no_property_added(self) -> None:
        text = "---\ntype: cfp\nname: Drop\n---\n\n## Notes\n\n_Add notes here._\n"
        self.note("2026/drop.md", text)
        arch.archive_orphans(self.data, self.archive, set())
        moved_text = (self.archive / "2026/drop.md").read_text(encoding="utf-8")
        self.assertEqual(moved_text, text)
        self.assertNotIn("archived", moved_text)

    def test_preserves_year_layout(self) -> None:
        self.note("2027/deep/note.md")
        arch.archive_orphans(self.data, self.archive, set())
        self.assertTrue((self.archive / "2027/deep/note.md").is_file())

    def test_dry_run_moves_nothing(self) -> None:
        self.note("2026/drop.md")
        moved = arch.archive_orphans(self.data, self.archive, set(), dry_run=True)
        self.assertEqual(moved, ["2026/drop.md"])
        self.assertTrue((self.data / "2026/drop.md").is_file())
        self.assertFalse(self.archive.exists())

    def test_conflicting_copies_get_collision_names_without_overwriting(self) -> None:
        self.note("2026/drop.md")
        self.note("2027/other.md")
        destination = self.archive / "2026/drop.md"
        destination.parent.mkdir(parents=True)
        destination.write_text("older curated archive", encoding="utf-8")

        moved = arch.archive_orphans(self.data, self.archive, set())

        self.assertEqual(moved, ["2026/drop-collision-1.md", "2027/other.md"])
        self.assertEqual(destination.read_text(encoding="utf-8"), "older curated archive")
        self.assertFalse((self.data / "2026/drop.md").exists())
        self.assertFalse((self.data / "2027/other.md").exists())
        self.assertTrue((self.archive / "2026/drop-collision-1.md").is_file())

    def test_identical_archive_copy_collapses_without_a_write(self) -> None:
        text = "---\ntype: cfp\nname: Drop\n---\n\n## Notes\n"
        self.note("2026/drop.md", text)
        destination = self.archive / "2026/drop.md"
        destination.parent.mkdir(parents=True)
        destination.write_text(text, encoding="utf-8")

        self.assertEqual(arch.archive_orphans(self.data, self.archive, set()), [])
        self.assertEqual(destination.read_text(encoding="utf-8"), text)
        self.assertFalse((self.data / "2026/drop.md").exists())
        self.assertEqual(arch.archive_orphans(self.data, self.archive, set()), [])

    def test_identical_dry_run_keeps_duplicate_in_place(self) -> None:
        text = "---\ntype: cfp\nname: Drop\n---\n\n## Notes\n"
        self.note("2026/drop.md", text)
        destination = self.archive / "2026/drop.md"
        destination.parent.mkdir(parents=True)
        destination.write_text(text, encoding="utf-8")

        self.assertEqual(arch.archive_orphans(self.data, self.archive, set(), dry_run=True), [])
        self.assertTrue((self.data / "2026/drop.md").is_file())
        self.assertEqual(destination.read_text(encoding="utf-8"), text)

    def test_superseded_curated_note_moves_after_reconciliation(self) -> None:
        text = "---\ntype: cfp\nstatus: shortlisted\n---\n\n## Notes\n\nSubmitted already.\n"
        self.note("2026/old.md", text)
        moved = arch.archive_orphans(
            self.data, self.archive, set(), superseded={"2026/old.md"}
        )
        self.assertEqual(moved, ["2026/old.md"])
        self.assertEqual((self.archive / "2026/old.md").read_text(encoding="utf-8"), text)


class TestLoadManifests(ArchiveTestCase):
    def test_union_of_multiple_manifests(self) -> None:
        a = Path(self._tmp.name) / "a.json"
        b = Path(self._tmp.name) / "b.json"
        a.write_text(json.dumps(["2026/x.md", "2026/shared.md"]), encoding="utf-8")
        b.write_text(json.dumps(["2026/shared.md", "2027/y.md"]), encoding="utf-8")
        self.assertEqual(
            arch.load_manifests([a, b]),
            {"2026/x.md", "2026/shared.md", "2027/y.md"},
        )

    def test_missing_manifest_fails_closed(self) -> None:
        with self.assertRaises(FileNotFoundError):
            arch.load_manifests([Path(self._tmp.name) / "nope.json"])

    def test_unsafe_manifest_paths_are_rejected(self) -> None:
        path = Path(self._tmp.name) / "bad.json"
        path.write_text(json.dumps(["../outside.md"]), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "unsafe"):
            arch.load_manifests([path])


class TestNotePathAndManifest(unittest.TestCase):
    def test_note_path_and_write_manifest(self) -> None:
        from cfp_writer import note_path, write_manifest

        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            from cfp import CFP
            cfp = CFP(
                name="PyTexas 2027",
                source="manual",
                cfp_close=datetime.date(2027, 1, 15),
                event_date=datetime.date(2027, 4, 16),
            )
            p = note_path(data, cfp)
            self.assertEqual(p, data / "2027" / "2027-01-15_pytexas-2027.md")
            mf = data / "manifest.json"
            write_manifest(mf, [p], data)
            self.assertEqual(json.loads(mf.read_text(encoding="utf-8")), ["2027/2027-01-15_pytexas-2027.md"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
