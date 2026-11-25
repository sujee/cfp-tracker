#!/usr/bin/env python3
"""Integration tests for CFP identity, revision renames, and duplicate merges."""
from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cfp import CFP, parse_date
import cfp_writer as writer
from reconcile import Existing, reconcile_cfps, select_current_groups


def load_archiver():
    spec = importlib.util.spec_from_file_location("reconcile_test_archiver", ROOT / "src/archive-orphans.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


archiver = load_archiver()


def cfp(**overrides) -> CFP:
    value = {
        "name": "Example Summit 2027",
        "event_date": "2027-06-01",
        "location": "London, UK",
        "country": "UK",
        "cfp_close": "2026-12-01",
        "topics": ["ai"],
        "event_url": "https://example.test",
        "cfp_url": "https://sessionize.test/example-2027",
        "source": "developers.events",
    }
    value.update(overrides)
    metadata = {
        key: value.pop(key)
        for key in list(value)
        if key.startswith("_") or key == "closed"
    }
    return CFP(
        name=value["name"],
        source=value["source"],
        event_url=value["event_url"],
        cfp_url=value["cfp_url"],
        event_date=parse_date(value["event_date"]),
        cfp_close=parse_date(value["cfp_close"]),
        event_date_text=value["event_date"],
        cfp_close_text=value["cfp_close"],
        location=value["location"],
        country=value["country"],
        topics=tuple(value["topics"]),
        languages=tuple(value.get("languages", ())),
        benefits=tuple(value.get("benefits", ())),
        event_type=value.get("event_type"),
        metadata=metadata,
    )


class SelectCurrentGroupsTest(unittest.TestCase):
    def test_same_target_prefers_higher_priority_source(self) -> None:
        groups = select_current_groups(
            {
                "open-tech-cfps": [cfp(source="open-tech-cfps")],
                "developers.events": [cfp()],
            }
        )

        self.assertEqual(len(groups), 1)
        self.assertEqual([candidate.source for candidate in groups[0]], ["developers.events"])

    def test_compatible_revisions_prefer_later_deadline(self) -> None:
        earlier = cfp(cfp_close="2026-12-01")
        later = cfp(cfp_close="2026-12-15")

        groups = select_current_groups({"developers.events": [earlier, later]})

        self.assertEqual(len(groups), 1)
        self.assertEqual(
            [candidate.cfp.cfp_close_value for candidate in groups[0]],
            ["2026-12-15", "2026-12-01"],
        )

    def test_compatible_names_and_normalized_urls_merge(self) -> None:
        first = cfp()
        second = cfp(
            name="Example Summit and Conference 2027",
            cfp_url="HTTPS://SESSIONIZE.TEST/example-2027/?utm_source=feed",
        )

        groups = select_current_groups({"developers.events": [first, second]})

        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0]), 2)

    def test_incompatible_names_sharing_a_form_stay_separate(self) -> None:
        first = cfp(name="HalfStack Phoenix 2027")
        second = cfp(name="HalfStack Vienna 2027")

        groups = select_current_groups({"developers.events": [first, second]})

        self.assertEqual(len(groups), 2)
        self.assertTrue(all(len(group) == 1 for group in groups))

    def test_matching_remains_winner_relative_not_transitive(self) -> None:
        first = cfp(name="AI Con")
        bridge = cfp(name="Con Europe AI")
        third = cfp(name="Con Europe")
        self.assertTrue(writer._names_compatible(first.name, bridge.name))
        self.assertTrue(writer._names_compatible(bridge.name, third.name))
        self.assertFalse(writer._names_compatible(first.name, third.name))

        groups = select_current_groups({"developers.events": [first, bridge, third]})
        group_by_name = {
            candidate.cfp.name: index
            for index, group in enumerate(groups)
            for candidate in group
        }

        self.assertEqual(group_by_name[first.name], group_by_name[bridge.name])
        self.assertNotEqual(group_by_name[bridge.name], group_by_name[third.name])

    def test_selection_has_no_note_side_effects(self) -> None:
        rows = {"developers.events": [cfp()]}
        original = cfp()
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            with (
                mock.patch("reconcile._existing_notes") as read_notes,
                mock.patch.object(writer, "upsert") as upsert,
            ):
                groups = select_current_groups(rows, data_dir=data_dir)

            self.assertEqual(len(groups), 1)
            read_notes.assert_not_called()
            upsert.assert_not_called()
            self.assertFalse(data_dir.exists())
        self.assertEqual(rows, {"developers.events": [original]})


class ReconcileTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name) / "data"
        self.archive_dir = Path(self.tmp.name) / "archived"
        self.data.mkdir()
        writer.reset_cfp_url_index()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def curate(self, path: Path) -> None:
        text = path.read_text(encoding="utf-8")
        text = text.replace("shortlist: false", "shortlist: true")
        text = text.replace("dismissed: false", "dismissed: true")
        text = text.replace("submissions: []", 'submissions: ["[[My talk]]"]')
        text = text.replace("updated:", "priority: high\nupdated:", 1)
        text = text.replace("_Add notes here._", "Bring the demo.")
        path.write_text(text, encoding="utf-8")

    def archive(self, result) -> None:
        archiver.archive_orphans(
            self.data,
            self.archive_dir,
            result.produced,
            superseded=result.superseded,
        )

    def test_deadline_extension_updates_and_renames_existing_note(self) -> None:
        original = cfp()
        self.assertEqual(writer.upsert(self.data, original, today="2026-11-01T00:00:00"), "new")
        old_path = writer.note_path(self.data, original)
        self.curate(old_path)

        current = cfp(cfp_close="2026-12-15")
        result = reconcile_cfps(self.data, {"developers.events": [current]}, today="2026-12-01T00:00:00")
        new_path = writer.note_path(self.data, current)
        self.assertEqual(result.produced, {new_path.relative_to(self.data).as_posix()})
        self.assertFalse(result.superseded)
        self.assertFalse(old_path.exists())
        self.assertEqual(result.summaries["developers.events"]["updated"], 1)

        fm, body = writer._read_frontmatter(new_path)
        self.assertNotIn("replaces", fm)
        self.assertTrue(fm["shortlist"])
        self.assertTrue(fm["dismissed"])
        self.assertEqual(fm["submissions"], ["[[My talk]]"])
        self.assertEqual(fm["priority"], "high")
        self.assertEqual(writer._as_str(fm["created"]), "2026-11-01T00:00:00")
        self.assertEqual(writer._as_str(fm["updated"]), "2026-12-01T00:00:00")
        self.assertIn("Bring the demo.", body)

        self.archive(result)
        self.assertFalse(old_path.exists())
        self.assertFalse((self.archive_dir / old_path.relative_to(self.data)).exists())
        self.assertTrue(new_path.is_file())

    def test_curated_close_survives_reconciliation(self) -> None:
        # A feed can be wrong about a deadline. ``curated_fields: [cfp_close]``
        # keeps the corrected value across a refresh and records the disagreement.
        original = cfp()
        self.assertEqual(writer.upsert(self.data, original, today="2026-11-01T00:00:00"), "new")
        path = writer.note_path(self.data, original)
        text = path.read_text(encoding="utf-8").replace(
            "cfp_close: 2026-12-01",
            "curated_fields: [cfp_close]\ncfp_close: 2026-12-20",
        )
        path.write_text(text, encoding="utf-8")

        result = reconcile_cfps(self.data, {"developers.events": [original]}, today="2026-11-21T00:00:00")

        self.assertEqual(result.summaries["developers.events"]["updated"], 1)
        self.assertEqual(result.produced, {path.relative_to(self.data).as_posix()})
        fm, body = writer._read_frontmatter(path)
        self.assertEqual(writer._as_str(fm["cfp_close"]), "2026-12-20")
        self.assertIs(fm["conflict"], True)
        self.assertIn("cfp_close: kept `2026-12-20`, source says `2026-12-01`", body)
        self.assertTrue(path.is_file())

    def test_revision_read_failure_preserves_original_and_writes_no_target(self) -> None:
        original = cfp()
        writer.upsert(self.data, original, today="2026-11-01T00:00:00")
        old_path = writer.note_path(self.data, original)
        self.curate(old_path)
        before = old_path.read_bytes()
        current = cfp(cfp_close="2026-12-15")
        new_path = writer.note_path(self.data, current)
        original_read = Path.read_text

        def fail_old_read(path, *args, **kwargs):
            if path == old_path:
                raise OSError("simulated predecessor read failure")
            return original_read(path, *args, **kwargs)

        with mock.patch.object(Path, "read_text", new=fail_old_read):
            with self.assertRaisesRegex(OSError, "predecessor read failure"):
                writer.upsert(
                    self.data,
                    current,
                    previous_path=old_path,
                    target_path=new_path,
                    deduplicate=False,
                    allow_source_takeover=True,
                )
        self.assertEqual(old_path.read_bytes(), before)
        self.assertFalse(new_path.exists())

    def test_revision_write_failure_recovers_from_single_renamed_note(self) -> None:
        original = cfp()
        writer.upsert(self.data, original, today="2026-11-01T00:00:00")
        old_path = writer.note_path(self.data, original)
        self.curate(old_path)
        before = old_path.read_bytes()
        current = cfp(cfp_close="2026-12-15")
        new_path = writer.note_path(self.data, current)

        with mock.patch.object(writer, "_write_if_changed", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                reconcile_cfps(self.data, {"developers.events": [current]})

        self.assertFalse(old_path.exists())
        self.assertEqual(new_path.read_bytes(), before)
        result = reconcile_cfps(self.data, {"developers.events": [current]})
        fm, body = writer._read_frontmatter(new_path)
        self.assertEqual(writer._as_str(fm["cfp_close"]), "2026-12-15")
        self.assertTrue(fm["shortlist"])
        self.assertNotIn("replaces", fm)
        self.assertFalse(result.superseded)
        self.assertIn("Bring the demo.", body)
        self.assertFalse(old_path.exists())

    def test_partial_write_leaves_renamed_original_intact(self) -> None:
        original = cfp()
        writer.upsert(self.data, original, today="2026-11-01T00:00:00")
        old_path = writer.note_path(self.data, original)
        self.curate(old_path)
        before = old_path.read_bytes()
        current = cfp(cfp_close="2026-12-15")
        new_path = writer.note_path(self.data, current)
        real_fdopen = writer.os.fdopen

        class PartialFailureStream:
            def __init__(self, descriptor):
                self.stream = real_fdopen(descriptor, "w", encoding="utf-8")

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.stream.close()

            def write(self, text):
                self.stream.write(text[:40])
                raise OSError("simulated partial write")

            def flush(self):
                self.stream.flush()

            def fileno(self):
                return self.stream.fileno()

        with mock.patch.object(
            writer.os, "fdopen", side_effect=lambda fd, *args, **kwargs: PartialFailureStream(fd)
        ):
            with self.assertRaisesRegex(OSError, "partial write"):
                reconcile_cfps(self.data, {"developers.events": [current]})

        self.assertFalse(old_path.exists())
        self.assertEqual(new_path.read_bytes(), before)
        self.assertFalse(list(new_path.parent.glob(f".{new_path.name}.*.tmp")))

        result = reconcile_cfps(self.data, {"developers.events": [current]})
        fm, body = writer._read_frontmatter(new_path)
        self.assertTrue(fm["shortlist"])
        self.assertNotIn("replaces", fm)
        self.assertFalse(result.superseded)
        self.assertIn("Bring the demo.", body)

    def test_revision_with_duplicate_merge_records_only_duplicate_lineage(self) -> None:
        original = cfp()
        writer.upsert(self.data, original, today="2026-11-01T00:00:00")
        original_path = writer.note_path(self.data, original)
        self.curate(original_path)
        duplicate = cfp(name="Example Summit and Conference 2027", source="open-tech-cfps")
        writer.upsert(self.data, duplicate, deduplicate=False, allow_source_takeover=True)
        duplicate_path = writer.note_path(self.data, duplicate)

        current = cfp(cfp_close="2026-12-15")
        result = reconcile_cfps(self.data, {"developers.events": [current]})
        target = writer.note_path(self.data, current)
        duplicate_rel = duplicate_path.relative_to(self.data).as_posix()

        self.assertFalse(original_path.exists())
        self.assertEqual(result.superseded, {duplicate_rel})
        fm, body = writer._read_frontmatter(target)
        self.assertEqual(fm["replaces"], [duplicate_rel])
        self.assertTrue(fm["shortlist"])
        self.assertIn("Bring the demo.", body)
        self.archive(result)
        self.assertTrue(target.is_file())
        self.assertFalse(duplicate_path.exists())

    def test_active_lower_priority_source_takes_over_stale_owner(self) -> None:
        original = cfp(name="SCaLE 24x")
        writer.upsert(self.data, original)
        old_path = writer.note_path(self.data, original)
        self.curate(old_path)
        current = cfp(
            name="Southern California Linux Expo - SCaLE 24x",
            source="open-tech-cfps",
        )

        result = reconcile_cfps(self.data, {"open-tech-cfps": [current]}, today="2026-11-20")
        current_path = writer.note_path(self.data, current)
        self.assertIn(current_path.relative_to(self.data).as_posix(), result.produced)
        self.archive(result)

        fm, body = writer._read_frontmatter(current_path)
        self.assertEqual(fm["source"], "open-tech-cfps")
        self.assertTrue(fm["shortlist"])
        self.assertIn("Bring the demo.", body)
        self.assertFalse(old_path.exists())

    def test_paused_higher_priority_source_retains_ownership(self) -> None:
        original = cfp()
        writer.upsert(self.data, original)
        old_path = writer.note_path(self.data, original)
        self.curate(old_path)
        current = cfp(name="Example Summit and Conference 2027", source="open-tech-cfps")

        result = reconcile_cfps(
            self.data,
            {"open-tech-cfps": [current]},
            skipped_sources={"developers.events"},
        )
        self.assertFalse(result.produced)
        self.assertFalse(result.superseded)
        self.assertTrue(old_path.is_file())
        self.assertFalse(writer.note_path(self.data, current).exists())

    def test_existing_target_inherits_curation_from_older_duplicate(self) -> None:
        current = cfp(name="Example Summit 2027")
        writer.upsert(self.data, current)
        current_path = writer.note_path(self.data, current)
        older = cfp(name="Example Summit and Conference 2027", source="open-tech-cfps")
        writer.upsert(self.data, older, deduplicate=False, allow_source_takeover=True)
        older_path = writer.note_path(self.data, older)
        self.curate(older_path)

        result = reconcile_cfps(self.data, {"developers.events": [current]}, today="2026-11-20")
        self.assertIn(older_path.relative_to(self.data).as_posix(), result.superseded)
        self.archive(result)
        fm, body = writer._read_frontmatter(current_path)
        self.assertTrue(fm["shortlist"])
        self.assertIn("Bring the demo.", body)
        self.assertFalse(older_path.exists())

    def test_two_current_revisions_choose_the_later_deadline(self) -> None:
        earlier = cfp(cfp_close="2026-12-01")
        later = cfp(cfp_close="2026-12-15")
        for value in (earlier, later):
            writer.upsert(self.data, value, deduplicate=False, allow_source_takeover=True)
        earlier_path = writer.note_path(self.data, earlier)
        later_path = writer.note_path(self.data, later)

        result = reconcile_cfps(
            self.data, {"developers.events": [earlier, later]}, today="2026-12-01"
        )
        self.assertEqual(
            result.produced, {later_path.relative_to(self.data).as_posix()}
        )
        self.archive(result)
        self.assertTrue(later_path.is_file())
        self.assertFalse(earlier_path.exists())

    def test_same_properties_rename_legacy_path_to_canonical_target(self) -> None:
        current = cfp()
        writer.upsert(self.data, current, today="2026-11-01T00:00:00")
        canonical = writer.note_path(self.data, current)
        legacy = canonical.with_name("legacy-name.md")
        canonical.rename(legacy)

        result = reconcile_cfps(
            self.data, {"developers.events": [current]}, today="2026-12-01T00:00:00"
        )
        self.assertTrue(canonical.is_file())
        self.assertFalse(legacy.exists())
        self.assertIn(canonical.relative_to(self.data).as_posix(), result.produced)
        self.assertFalse(result.superseded)
        self.assertEqual(result.summaries["developers.events"]["updated"], 1)
        fm, _ = writer._read_frontmatter(canonical)
        self.assertEqual(writer._as_str(fm["updated"]), "2026-11-01T00:00:00")
        self.assertNotIn("replaces", fm)
        self.archive(result)
        self.assertTrue(canonical.is_file())
        self.assertFalse(legacy.exists())
        self.assertFalse((self.archive_dir / legacy.relative_to(self.data)).exists())

    def test_sticky_allowed_event_type_survives_deadline_change(self) -> None:
        original = cfp(name="Community Meetup 2027", event_type="conference")
        writer.upsert(self.data, original)
        current = cfp(name="Community Meetup 2027", cfp_close="2026-12-15")
        result = reconcile_cfps(self.data, {"developers.events": [current]})
        path = writer.note_path(self.data, current)
        self.assertTrue(path.is_file())
        fm, _ = writer._read_frontmatter(path)
        self.assertEqual(fm["event_type"], "conference")

    def test_later_refresh_preserves_edits_after_revision(self) -> None:
        original = cfp()
        writer.upsert(self.data, original, today="2026-11-01T00:00:00")
        self.curate(writer.note_path(self.data, original))
        current = cfp(cfp_close="2026-12-15")
        reconcile_cfps(self.data, {"developers.events": [current]}, today="2026-12-01T00:00:00")
        canonical = writer.note_path(self.data, current)
        text = canonical.read_text(encoding="utf-8")
        self.assertNotIn("replaces:", text)
        text = text.replace("priority: high", "live_edit: keep-me")
        text = text.replace("shortlist: true", "shortlist: false")
        text = text.replace("dismissed: true", "dismissed: false")
        text = text.replace('submissions: ["[[My talk]]"]', "submissions: []")
        canonical.write_text(text.replace("Bring the demo.", "Live target edit."), encoding="utf-8")

        second = reconcile_cfps(self.data, {"developers.events": [current]}, today="2026-12-02")
        fm, body = writer._read_frontmatter(canonical)
        self.assertEqual(fm["live_edit"], "keep-me")
        self.assertFalse(fm["shortlist"])
        self.assertFalse(fm["dismissed"])
        self.assertEqual(fm["submissions"], [])
        self.assertNotIn("priority", fm)
        self.assertEqual(writer._as_str(fm["updated"]), "2026-12-01T00:00:00")
        self.assertIn("Live target edit.", body)
        self.assertNotIn("Bring the demo.", body)
        self.assertEqual(second.summaries["developers.events"]["new"], 0)
        before = canonical.read_bytes()
        reconcile_cfps(self.data, {"developers.events": [current]}, today="2026-12-03")
        self.assertEqual(canonical.read_bytes(), before)

    def test_standalone_revision_has_no_superseded_manifest_entry(self) -> None:
        original = cfp()
        writer.upsert(self.data, original)
        old_path = writer.note_path(self.data, original)
        self.curate(old_path)
        current = cfp(cfp_close="2026-12-15")
        produced_path = self.data.parent / "produced.json"
        superseded_path = self.data.parent / "superseded.json"

        counts = writer.emit_cfps(
            self.data,
            [current],
            manifest=produced_path,
            superseded_manifest=superseded_path,
            today="2026-12-01",
        )
        self.assertEqual(counts["found"], 1)
        new_path = writer.note_path(self.data, current)
        self.assertFalse(old_path.exists())
        produced = archiver.load_manifests([produced_path])
        superseded = archiver.load_manifests([superseded_path])
        self.assertEqual(produced, {new_path.relative_to(self.data).as_posix()})
        self.assertFalse(superseded)

        archiver.archive_orphans(
            self.data, self.archive_dir, produced, superseded=superseded
        )
        fm, body = writer._read_frontmatter(new_path)
        self.assertTrue(fm["shortlist"])
        self.assertIn("Bring the demo.", body)
        self.assertNotIn("replaces", fm)
        self.assertFalse(old_path.exists())
        self.assertFalse((self.archive_dir / old_path.relative_to(self.data)).exists())

    def test_invalid_preferred_target_falls_back_to_valid_source_note(self) -> None:
        import contextlib
        import io

        preferred = cfp()
        writer.upsert(self.data, preferred)
        preferred_path = writer.note_path(self.data, preferred)
        preferred_path.write_text("---\ninvalid: [yaml\n---\nbody\n", encoding="utf-8")
        alternative = cfp(name="Example Summit and Conference 2027", source="open-tech-cfps")
        writer.upsert(self.data, alternative, deduplicate=False, allow_source_takeover=True)
        alternative_path = writer.note_path(self.data, alternative)
        before = alternative_path.read_bytes()

        with contextlib.redirect_stderr(io.StringIO()):
            result = reconcile_cfps(
                self.data,
                {
                    "developers.events": [preferred],
                    "open-tech-cfps": [alternative],
                },
            )
        self.assertEqual(
            result.produced, {alternative_path.relative_to(self.data).as_posix()}
        )
        self.archive(result)
        self.assertEqual(alternative_path.read_bytes(), before)
        self.assertTrue(preferred_path.is_file())

    def test_resolved_allowed_type_survives_curated_excluded_predecessor(self) -> None:
        allowed = cfp(name="Community Meetup 2027", event_type="conference")
        writer.upsert(self.data, allowed)
        excluded = cfp(
            name="Community Meetup and Conference 2027",
            event_type="conference",
        )
        writer.upsert(self.data, excluded, deduplicate=False, allow_source_takeover=True)
        excluded_path = writer.note_path(self.data, excluded)
        excluded_path.write_text(
            excluded_path.read_text(encoding="utf-8").replace(
                "event_type: conference", "event_type: meetup"
            ),
            encoding="utf-8",
        )
        self.curate(excluded_path)
        current = cfp(name="Community Meetup 2027", cfp_close="2026-12-15")

        result = reconcile_cfps(self.data, {"developers.events": [current]})
        target = writer.note_path(self.data, current)
        self.assertTrue(target.is_file())
        self.assertIn(target.relative_to(self.data).as_posix(), result.produced)
        fm, _ = writer._read_frontmatter(target)
        self.assertEqual(fm["event_type"], "conference")

    def test_successive_revisions_keep_live_descendant_edits(self) -> None:
        original = cfp(cfp_close="2026-12-01")
        writer.upsert(self.data, original, today="2026-11-01T00:00:00")
        first_path = writer.note_path(self.data, original)
        self.curate(first_path)
        intermediate = cfp(cfp_close="2026-12-15")
        reconcile_cfps(
            self.data, {"developers.events": [intermediate]}, today="2026-12-01"
        )
        second_path = writer.note_path(self.data, intermediate)
        text = second_path.read_text(encoding="utf-8")
        self.assertNotIn("replaces:", text)
        text = text.replace("priority: high", "live_edit: keep-me")
        text = text.replace("shortlist: true", "shortlist: false")
        text = text.replace("dismissed: true", "dismissed: false")
        text = text.replace('submissions: ["[[My talk]]"]', "submissions: []")
        second_path.write_text(
            text.replace("Bring the demo.", "Current intermediate edit."),
            encoding="utf-8",
        )

        current = cfp(cfp_close="2026-12-31")
        result = reconcile_cfps(
            self.data, {"developers.events": [current]}, today="2026-12-02"
        )
        target = writer.note_path(self.data, current)
        fm, body = writer._read_frontmatter(target)
        self.assertEqual(fm["live_edit"], "keep-me")
        self.assertFalse(fm["shortlist"])
        self.assertFalse(fm["dismissed"])
        self.assertEqual(fm["submissions"], [])
        self.assertNotIn("priority", fm)
        self.assertEqual(writer._as_str(fm["created"]), "2026-11-01T00:00:00")
        self.assertIn("Current intermediate edit.", body)
        self.assertNotIn("Bring the demo.", body)
        self.assertNotIn("replaces", fm)
        self.assertFalse(result.superseded)
        self.assertFalse(first_path.exists())
        self.assertFalse(second_path.exists())

    def test_revision_preserves_existing_duplicate_lineage_without_adding_old_path(self) -> None:
        original = cfp()
        writer.upsert(self.data, original)
        old_path = writer.note_path(self.data, original)
        duplicate_rel = "2026/2026-01-01_merged-duplicate.md"
        old_path.write_text(
            old_path.read_text(encoding="utf-8").replace(
                "updated:", f"replaces: [{duplicate_rel}]\nupdated:", 1
            ),
            encoding="utf-8",
        )

        current = cfp(cfp_close="2026-12-15")
        result = reconcile_cfps(self.data, {"developers.events": [current]})
        target = writer.note_path(self.data, current)
        fm, _ = writer._read_frontmatter(target)

        self.assertEqual(fm["replaces"], [duplicate_rel])
        self.assertFalse(result.superseded)
        self.assertFalse(old_path.exists())
        self.assertTrue(target.is_file())

    def test_reversion_uses_live_descendant_and_never_replaces_itself(self) -> None:
        original = cfp(name="Community Meetup 2027", event_type="conference")
        writer.upsert(self.data, original)
        first_path = writer.note_path(self.data, original)
        text = first_path.read_text(encoding="utf-8")
        first_path.write_text(
            text.replace("shortlist: false", "shortlist: true").replace(
                "_Add notes here._", "Original ancestor notes."
            ),
            encoding="utf-8",
        )
        intermediate = cfp(name="Community Meetup 2027", cfp_close="2026-12-15")
        reconcile_cfps(self.data, {"developers.events": [intermediate]})
        second_path = writer.note_path(self.data, intermediate)
        second_path.write_text(
            second_path.read_text(encoding="utf-8")
            .replace("shortlist: true", "shortlist: false")
            .replace("Original ancestor notes.", "Live descendant edit."),
            encoding="utf-8",
        )

        # Revert to the original filename, then move forward to a third path.
        reconcile_cfps(self.data, {"developers.events": [original]})
        reverted_fm, _ = writer._read_frontmatter(first_path)
        self.assertNotIn(
            first_path.relative_to(self.data).as_posix(),
            reverted_fm.get("replaces", []),
        )
        final = cfp(name="Community Meetup 2027", cfp_close="2026-12-31")
        reconcile_cfps(self.data, {"developers.events": [final]})
        final_path = writer.note_path(self.data, final)
        fm, body = writer._read_frontmatter(final_path)
        self.assertEqual(fm["event_type"], "conference")
        self.assertFalse(fm["shortlist"])
        self.assertIn("Live descendant edit.", body)
        self.assertNotIn("Original ancestor notes.", body)
        self.assertNotIn("replaces", fm)
        self.assertFalse(first_path.exists())
        self.assertFalse(second_path.exists())

    def test_fallback_does_not_supersede_paused_url_less_manual_note(self) -> None:
        manual = cfp(cfp_url="", source="manual")
        writer.upsert(self.data, manual)
        manual_path = writer.note_path(self.data, manual)
        self.curate(manual_path)
        before = manual_path.read_bytes()
        alternative = cfp(
            name="Example Summit and Conference 2027", source="open-tech-cfps"
        )

        result = reconcile_cfps(
            self.data,
            {"developers.events": [cfp()], "open-tech-cfps": [alternative]},
            skipped_sources={"manual"},
        )
        self.assertNotIn(
            manual_path.relative_to(self.data).as_posix(), result.superseded
        )
        self.archive(result)
        self.assertTrue(manual_path.is_file())
        self.assertEqual(manual_path.read_bytes(), before)

    def test_second_reconciliation_is_unchanged(self) -> None:
        current = cfp()
        first = reconcile_cfps(self.data, {"developers.events": [current]}, today="2026-11-01T00:00:00")
        path = writer.note_path(self.data, current)
        mtime = path.stat().st_mtime_ns
        self.archive(first)

        second = reconcile_cfps(self.data, {"developers.events": [current]}, today="2026-11-02")
        self.assertEqual(second.summaries["developers.events"]["unchanged"], 1)
        self.assertEqual(path.stat().st_mtime_ns, mtime)
        self.assertFalse(second.superseded)

    def test_one_curated_duplicate_loser_converges(self) -> None:
        old = cfp(name="Example Summit 2027")
        writer.upsert(self.data, old)
        old_path = writer.note_path(self.data, old)
        self.curate(old_path)

        # A differently named note already exists from a less descriptive feed.
        other = cfp(name="Example Summit and Conference 2027", source="open-tech-cfps")
        writer.upsert(
            self.data, other, deduplicate=False, allow_source_takeover=True
        )
        other_path = writer.note_path(self.data, other)

        result = reconcile_cfps(self.data, {"developers.events": [old]}, today="2026-11-20")
        self.archive(result)
        self.assertTrue(old_path.is_file())
        self.assertFalse(other_path.exists())
        self.assertFalse(writer.note_path(self.data, other).exists())

    def test_curated_value_migrates_from_a_duplicate_loser(self) -> None:
        # A curated note at the old path plus a plain note already at the current
        # row's path: the curated value must move to the live target instead of
        # being replaced by the target's source value.
        loser = cfp(name="Example Summit and Conference 2027")
        writer.upsert(self.data, loser)
        loser_path = writer.note_path(self.data, loser)
        text = loser_path.read_text(encoding="utf-8")
        text = text.replace(
            "location: London, UK",
            "curated_fields: [location]\nlocation: New York, USA",
        )
        loser_path.write_text(text, encoding="utf-8")

        current = cfp(location="Barcelona, Spain")
        writer.upsert(self.data, current, deduplicate=False)
        target = writer.note_path(self.data, current)

        result = reconcile_cfps(self.data, {"developers.events": [cfp()]}, today="2026-11-20")

        fm, _ = writer._read_frontmatter(target)
        self.assertEqual(fm["location"], "New York, USA")
        self.assertEqual(fm["curated_fields"], ["location"])
        self.assertIn(loser_path.relative_to(self.data).as_posix(), fm["replaces"])
        self.archive(result)
        self.assertFalse(loser_path.exists())


class ExistingCuratedTest(unittest.TestCase):
    """``## Conflict`` is writer-owned, so it must not count as user curation."""

    CONFLICT = "\n## Conflict\n\n- location: kept `New York, USA`, source says `—`\n\n"

    def note(self, body: str, fm=None) -> Existing:
        return Existing(
            Path("data/2026/x.md"),
            "https://sessionize.test/example-2027",
            "developers.events",
            "Example Summit 2027",
            {"type": "cfp", "conflict": True} if fm is None else fm,
            body,
        )

    def test_conflict_only_note_is_not_curated(self) -> None:
        self.assertFalse(self.note(self.CONFLICT + "## Notes\n\n_Add notes here._\n").curated)

    def test_conflict_section_does_not_mask_body_notes(self) -> None:
        self.assertTrue(self.note(self.CONFLICT + "## Notes\n\nBring the demo.\n").curated)

    def test_curated_fields_still_count_as_curation(self) -> None:
        fm = {"type": "cfp", "conflict": True, "curated_fields": ["location"]}
        self.assertTrue(self.note(self.CONFLICT + "## Notes\n\n", fm=fm).curated)


if __name__ == "__main__":
    unittest.main(verbosity=2)
