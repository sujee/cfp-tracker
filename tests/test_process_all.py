#!/usr/bin/env python3
"""Tests for the collect/reconcile/archive pipeline and its reporting."""
from __future__ import annotations

import datetime
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def load_process_all():
    spec = importlib.util.spec_from_file_location("process_all", ROOT / "src/process-all.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pa = load_process_all()
import config
from cfp import CFP, parse_date
from source_api import CFPCollection
import cfp_writer as writer


def sample_cfp(**overrides) -> CFP:
    value = {
        "name": "Wrapper Summit 2027",
        "event_date": "2027-04-01",
        "location": "Online",
        "country": "Online",
        "cfp_close": "2027-01-15",
        "topics": ("ai",),
        "event_url": "https://example.test",
        "cfp_url": "https://example.test/cfp",
        "source": "developers.events",
    }
    value.update(overrides)
    return CFP(
        name=value["name"],
        source=value["source"],
        event_url=value["event_url"],
        cfp_url=value["cfp_url"],
        event_date=parse_date(value["event_date"]),
        cfp_close=parse_date(value["cfp_close"]),
        location=value["location"],
        country=value["country"],
        topics=tuple(value["topics"]),
    )


def collection(*cfps, source="developers.events") -> CFPCollection:
    return CFPCollection({source: list(cfps)}, {})


def empty_collection(selected, filters, strict=True) -> CFPCollection:
    return collection(source=selected[0].name)


def collected(*cfps):
    def collect(selected, filters, strict=True) -> CFPCollection:
        return collection(*cfps, source=selected[0].name)

    return collect


class TestPrintSummary(unittest.TestCase):
    def test_summary_reports_totals_and_on_disk_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / "2026").mkdir()
            (data / "2026/a.md").write_text("x", encoding="utf-8")
            (data / "2026/b.md").write_text("x", encoding="utf-8")
            rows = [
                {"source": "developers.events", "found": 10, "new": 2, "updated": 1, "unchanged": 7},
                {"source": "manual", "found": 4, "new": 0, "updated": 0, "unchanged": 4},
            ]
            buf = io.StringIO()
            with redirect_stdout(buf):
                pa.print_summary(rows, data)
            out = buf.getvalue()
            self.assertIn("CFP refresh summary", out)
            self.assertIn("Found 14 CFPs across 2 source(s)", out)
            self.assertIn("2 new", out)
            self.assertIn("2 notes on disk", out)

    def test_empty_summaries_prints_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            buf = io.StringIO()
            with redirect_stdout(buf):
                pa.print_summary([], Path(tmp))
            self.assertEqual(buf.getvalue(), "")


class TestEventTypeSummary(unittest.TestCase):
    def test_counts_sources_and_stars_included_types(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            notes = data / "2026"
            notes.mkdir()
            for name, source, event_type in [
                ("a", "developers.events", "conference"),
                ("b", "developers.events", "conference"),
                ("c", "manual", "summit"),
            ]:
                (notes / f"{name}.md").write_text(
                    "---\ntype: cfp\n"
                    f"event_name: {name}\nsource: {source}\nevent_type: {event_type}\n"
                    "created: 2026-11-11\nupdated: 2026-11-11\n---\n",
                    encoding="utf-8",
                )
            summaries = [
                {"source": "developers.events", "found": 2, "new": 0, "updated": 0, "unchanged": 2},
                {"source": "manual", "found": 1, "new": 0, "updated": 0, "unchanged": 1},
            ]
            counts = pa.collect_event_type_counts(data)
            buf = io.StringIO()
            with redirect_stdout(buf):
                pa.print_summary(summaries, data, included={"conference", "summit"})

        self.assertEqual(counts["developers.events"]["conference"], 2)
        self.assertEqual(counts["manual"]["summit"], 1)
        matrix = buf.getvalue().split("Event types", 1)[1]
        self.assertIn("conference ★", matrix)
        self.assertIn("summit ★", matrix)
        self.assertNotIn("meetup ★", matrix)
        dev = next(line for line in matrix.splitlines() if line.startswith("developers.events"))
        self.assertEqual(dev.split()[1:], ["2", "0", "0", "0", "0", "0", "0"])
        manual = next(line for line in matrix.splitlines() if line.startswith("manual"))
        self.assertEqual(manual.split()[1:], ["0", "0", "1", "0", "0", "0", "0"])


class PipelineTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data = self.root / "data"
        self.archive = self.root / "archived"
        self.data.mkdir()
        writer.reset_cfp_url_index()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def argv(self, *extra) -> list[str]:
        return [
            "process-all.py",
            "--out", str(self.data),
            "--archive", str(self.archive),
            "--input", str(self.root / "input"),
            "--no-prestige",
            *extra,
        ]

    def run_main(self, argv, **patches):
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(sys, "argv", argv))
            stack.enter_context(redirect_stdout(io.StringIO()))
            for name, value in patches.items():
                stack.enter_context(mock.patch.object(pa, name, value))
            return pa.main()

    def test_common_run_options_reach_every_selected_source(self) -> None:
        (self.root / "input").mkdir()
        cache = self.root / "chosen-cache"
        calls = []

        def collect(selected, filters, strict=True):
            source = selected[0]
            calls.append((source.name, source.context, filters))
            return collection(source=source.name)

        argv = self.argv(
            "--today", "2026-01-15",
            "--months-back", "4",
            "--past-days", "45",
            "--cache", str(cache),
            "--offline",
            "--no-archive",
        )
        with mock.patch.object(config, "INPUT_SOURCES", ["developers.events", "manual"]):
            self.assertEqual(self.run_main(argv, get_cfps=collect), 0)
        self.assertEqual([name for name, _, _ in calls], ["developers.events", "manual"])
        for _name, context, filters in calls:
            self.assertEqual(filters.as_of, datetime.date(2026, 1, 15))
            self.assertEqual(filters.close_on_or_after, datetime.date(2025, 12, 1))
            self.assertEqual(context.cache, cache.resolve())
            self.assertEqual(context.input_dir, (self.root / "input").resolve())
            self.assertTrue(context.offline)

    def test_default_lookback_is_90_days(self) -> None:
        contexts = []

        def collect(selected, filters, strict=True):
            contexts.append(filters)
            return collection(source=selected[0].name)

        argv = self.argv("--today", "2026-11-15", "--no-archive")
        with mock.patch.object(config, "INPUT_SOURCES", ["developers.events"]):
            self.assertEqual(self.run_main(argv, get_cfps=collect), 0)
        self.assertEqual(len(contexts), 1)
        self.assertEqual(contexts[0].close_on_or_after, datetime.date(2026, 8, 17))

    def test_default_output_and_archive_folders_are_under_cfps(self) -> None:
        (self.root / "input").mkdir()
        archived = mock.Mock(return_value=[])
        cfp = sample_cfp()

        previous = os.getcwd()
        os.chdir(self.root)
        try:
            argv = ["process-all.py", "--today", "2026-11-15", "--no-prestige"]
            with mock.patch.object(config, "INPUT_SOURCES", ["developers.events"]):
                self.assertEqual(
                    self.run_main(
                        argv,
                        get_cfps=mock.Mock(side_effect=collected(cfp)),
                        _archive_orphans=archived,
                    ),
                    0,
                )
        finally:
            os.chdir(previous)

        data_dir = self.root / "cfps/data"
        self.assertEqual(archived.call_args.args[0], data_dir.resolve())
        self.assertEqual(
            archived.call_args.args[1], (self.root / "cfps/archived").resolve()
        )
        self.assertTrue(writer.note_path(data_dir, cfp).is_file())

    def test_archiver_receives_the_90_day_retention_cutoff(self) -> None:
        archived = mock.Mock(return_value=[])
        argv = self.argv("--today", "2026-11-15")
        with mock.patch.object(config, "INPUT_SOURCES", ["developers.events"]):
            self.assertEqual(
                self.run_main(
                    argv,
                    get_cfps=mock.Mock(side_effect=empty_collection),
                    _archive_orphans=archived,
                ),
                0,
            )
        self.assertEqual(
            archived.call_args.kwargs["retain_after"], datetime.date(2026, 8, 17)
        )

    def test_full_pipeline_retains_recent_orphans_and_archives_older_ones(self) -> None:
        recent = sample_cfp(
            name="Recent Summit",
            cfp_close="2026-11-01",
            cfp_url="https://example.test/recent-cfp",
        )
        older = sample_cfp(
            name="Older Summit",
            cfp_close="2026-08-16",
            cfp_url="https://example.test/older-cfp",
        )
        recent_path = writer.note_path(self.data, recent)
        older_path = writer.note_path(self.data, older)
        writer.upsert(self.data, recent)
        writer.upsert(self.data, older)

        with mock.patch.object(config, "INPUT_SOURCES", ["developers.events"]):
            result = self.run_main(
                self.argv("--today", "2026-11-15"),
                get_cfps=mock.Mock(side_effect=empty_collection),
            )

        self.assertEqual(result, 0)
        self.assertTrue(recent_path.is_file())
        self.assertFalse(older_path.exists())
        self.assertTrue(
            (self.archive / older_path.relative_to(self.data)).is_file()
        )

    def test_missing_manual_input_protects_existing_manual_notes(self) -> None:
        note = writer.note_path(self.data, sample_cfp(source="manual"))
        writer.upsert(self.data, sample_cfp(source="manual"))
        with mock.patch.object(config, "INPUT_SOURCES", ["manual"]):
            self.assertEqual(self.run_main(self.argv()), 0)
        self.assertTrue(note.is_file())
        self.assertFalse(self.archive.exists())

    def test_disabled_sources_are_not_collected_or_archived(self) -> None:
        paused = sample_cfp(name="Paused Summit", source="open-tech-cfps")
        path = writer.note_path(self.data, paused)
        writer.upsert(self.data, paused)
        collect = mock.Mock(side_effect=empty_collection)
        with mock.patch.object(config, "INPUT_SOURCES", ["developers.events"]):
            self.assertEqual(self.run_main(self.argv(), get_cfps=collect), 0)
        collect.assert_called_once()
        self.assertEqual(collect.call_args.args[0][0].name, "developers.events")
        self.assertTrue(path.is_file())

    def test_collection_failure_writes_and_archives_nothing(self) -> None:
        original = sample_cfp()
        path = writer.note_path(self.data, original)
        writer.upsert(self.data, original)
        before = path.read_bytes()
        with mock.patch.object(config, "INPUT_SOURCES", ["developers.events", "cfp.ninja"]):
            result = self.run_main(
                self.argv(),
                get_cfps=mock.Mock(side_effect=[collection(), RuntimeError("partial source")]),
            )
        self.assertEqual(result, 1)
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(self.archive.exists())

    def test_revision_renames_existing_note_even_with_no_archive(self) -> None:
        original = sample_cfp()
        writer.upsert(self.data, original, today="2026-11-01T00:00:00")
        old_path = writer.note_path(self.data, original)
        old_path.write_text(
            old_path.read_text(encoding="utf-8")
            .replace("status: new", "status: shortlisted")
            .replace("_Add notes here._", "Keep these notes."),
            encoding="utf-8",
        )
        current = sample_cfp(cfp_close="2027-02-15")
        new_path = writer.note_path(self.data, current)

        with mock.patch.object(config, "INPUT_SOURCES", ["developers.events"]):
            result = self.run_main(
                self.argv("--today", "2026-11-15", "--no-archive"),
                get_cfps=mock.Mock(side_effect=collected(current)),
            )

        self.assertEqual(result, 0)
        self.assertFalse(old_path.exists())
        self.assertTrue(new_path.is_file())
        self.assertFalse(self.archive.exists())
        fm, body = writer._read_frontmatter(new_path)
        self.assertEqual(fm["status"], "shortlisted")
        self.assertIn("Keep these notes.", body)
        self.assertNotIn("replaces", fm)
        self.assertEqual(writer._as_str(fm["created"]), "2026-11-01T00:00:00")

    def test_shared_today_reaches_writer_stamps(self) -> None:
        with mock.patch.object(config, "INPUT_SOURCES", ["developers.events"]):
            result = self.run_main(
                self.argv("--today", "2026-01-15", "--no-archive"),
                get_cfps=mock.Mock(side_effect=collected(sample_cfp())),
            )
        self.assertEqual(result, 0)
        fm, _ = writer._read_frontmatter(writer.note_path(self.data, sample_cfp()))
        self.assertEqual(writer._as_str(fm["created"]), "2026-01-15T00:00:00")
        self.assertEqual(writer._as_str(fm["updated"]), "2026-01-15T00:00:00")

    def test_prestige_runs_after_archive(self) -> None:
        events = []

        def archived(*args, **kwargs):
            events.append("archive")
            return []

        def prestige(*args, **kwargs):
            events.append("prestige")
            return subprocess.CompletedProcess([], 0, stdout="", stderr="")

        argv = self.argv("--prestige", str(ROOT / "prestige.md"))
        argv.remove("--no-prestige")
        with mock.patch.object(config, "INPUT_SOURCES", ["developers.events"]):
            result = self.run_main(
                argv,
                get_cfps=mock.Mock(side_effect=empty_collection),
                _archive_orphans=archived,
                subprocess=mock.Mock(run=mock.Mock(side_effect=prestige)),
            )
        self.assertEqual(result, 0)
        self.assertEqual(events, ["archive", "prestige"])

    def test_no_prestige_skips_subprocess(self) -> None:
        with (
            mock.patch.object(config, "INPUT_SOURCES", ["developers.events"]),
            mock.patch.object(pa, "get_cfps", side_effect=empty_collection),
            mock.patch.object(pa.subprocess, "run") as run,
        ):
            self.assertEqual(self.run_main(self.argv()), 0)
        run.assert_not_called()

    def test_invalid_source_selection_fails_before_collection(self) -> None:
        for selected, message in (([], "INPUT_SOURCES"), (["bad"], "bad")):
            with self.subTest(selected=selected), mock.patch.object(config, "INPUT_SOURCES", selected):
                with mock.patch.object(pa, "get_cfps") as collect:
                    with self.assertRaisesRegex(ValueError, message):
                        self.run_main(self.argv())
                collect.assert_not_called()

    def test_invalid_event_types_fail_before_collection(self) -> None:
        with (
            mock.patch.object(config, "EVENT_TYPES", []),
            mock.patch.object(pa, "get_cfps") as collect,
            mock.patch.object(sys, "argv", self.argv()),
        ):
            with self.assertRaisesRegex(ValueError, "EVENT_TYPES"):
                pa.main()
        collect.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
