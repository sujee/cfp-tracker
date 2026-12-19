#!/usr/bin/env python3
"""Tests for src/process-manual-input.py using real sample data.

Run from the project folder:

    python3 -m unittest discover -s tests -v

Offline. ``tests/fixtures/manual/input.sample.md`` is a copy of the real
``input/gmail1.md`` table (regenerate with ``tests/fixtures/extract_fixtures.py``).
"""
from __future__ import annotations

import datetime
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "manual"
sys.path.insert(0, str(ROOT / "src"))


def load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


pmi = load_module(ROOT / "src" / "process-manual-input.py", "pmi")
import cfp_writer as writer  # noqa: E402
import config  # noqa: E402
from cfp import CFP, CFPFilters  # noqa: E402
from reconcile import reconcile_cfps  # noqa: E402
from source_api import SourceContext  # noqa: E402

SAMPLE = (FIX / "input.sample.md").read_text(encoding="utf-8")


def run_manual_cli(arguments: list[str], cwd: str | None = None) -> subprocess.CompletedProcess:
    """Run the real CLI in a subprocess."""
    src_dir = ROOT / "src"
    code = (
        "import runpy, sys\n"
        f"sys.path.insert(0, {str(src_dir)!r})\n"
        f"runpy.run_path({str(src_dir / 'process-manual-input.py')!r}, run_name='__main__')\n"
    )
    return subprocess.run(
        [sys.executable, "-c", code, *arguments],
        capture_output=True,
        text=True,
        cwd=cwd,
    )


class TestNormalizeClose(unittest.TestCase):
    def test_formats(self) -> None:
        self.assertEqual(pmi._normalize_close("Dec 31, 2026"), "2026-12-31")
        self.assertEqual(pmi._normalize_close("Mar 1, 2027"), "2027-03-01")
        self.assertEqual(pmi._normalize_close("2027-03-01"), "2027-03-01")
        self.assertEqual(pmi._normalize_close("12/31/2026"), "2026-12-31")

    def test_unstated_qualifier_is_dropped(self) -> None:
        self.assertEqual(pmi._normalize_close("Early 2027 / Unstated"), "Early 2027")
        self.assertEqual(pmi._normalize_close("Dec 2026 / Unstated"), "Dec 2026")
        self.assertEqual(pmi._normalize_close("Unstated"), "Unstated")
        self.assertEqual(pmi._normalize_close(""), "—")


class TestParseRows(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.rows = pmi.parse_rows(SAMPLE)

    def test_header_and_separator_skipped(self) -> None:
        # gmail1.md has one header row + separator, then 5 data rows.
        self.assertEqual(len(self.rows), 5)
        self.assertIn("QCon London 2027", self.rows[0]["name"])
        self.assertIn("Agentic AI Summit 2027", self.rows[4]["name"])

    def test_columns_mapped(self) -> None:
        qcon = self.rows[0]
        self.assertEqual(qcon["location"], "London, UK")
        self.assertEqual(qcon["cfp_close"], "Early 2027")
        self.assertEqual(qcon["event_date"], "Apr 13–15, 2027")

    def test_name_and_url_extracted_from_markdown_link(self) -> None:
        dww = next(r for r in self.rows if "DeveloperWeek" in r["name"])
        self.assertEqual(dww["name"], "DeveloperWeek 2027 / AI DevWorld")  # not the raw link
        self.assertEqual(dww["event_url"], "https://www.developerweek.com/")  # unwrapped from Google

    def test_all_markdown_links_become_plain_names_and_direct_urls(self) -> None:
        expected = {
            "QCon London 2027": "https://qconlondon.com/",
            "Seattle Startup Summit 2027": "https://www.nvidia.com/gtc/",
            "DeveloperWeek 2027 / AI DevWorld": "https://www.developerweek.com/",
            "AI Engineer Europe 2027": "https://www.ai.engineer/",
            "Agentic AI Summit 2027": "https://events.linuxfoundation.org/",
        }
        self.assertEqual({r["name"]: r["event_url"] for r in self.rows}, expected)
        for row in self.rows:
            with self.subTest(name=row["name"]):
                self.assertNotRegex(row["name"], r"https?://|\]\(|\*\*")

    def test_parseable_close_is_normalised(self) -> None:
        ai_engineer = next(r for r in self.rows if "AI Engineer Europe 2027" in r["name"])
        self.assertEqual(ai_engineer["cfp_close"], "2026-12-31")

    def test_free_text_close_strips_unstated(self) -> None:
        dww = next(r for r in self.rows if "DeveloperWeek 2027" in r["name"])
        self.assertEqual(dww["cfp_close"], "Dec 2026")

    def test_topics_kept_as_text(self) -> None:
        ai_engineer = next(r for r in self.rows if "AI Engineer Europe 2027" in r["name"])
        self.assertIn("AI in Production", ai_engineer["topics"])

    def test_unrelated_wide_and_prestige_tables_are_ignored(self) -> None:
        unrelated = """\
| Service | Owner | CFP Open | CFP Close | Conference Date | Notes |
| --- | --- | --- | --- | --- | --- |
| Not a conference | Platform | Oct 2026 | Dec 2026 | May 7, 2027 | Ignore this |

| Criterion | Flagship | Major | Notable | Evidence | Score |
| --- | --- | --- | --- | --- | --- |
| Attendance | Huge | Large | Medium | Public data | 1 |
"""
        prestige = (ROOT / "prestige.md").read_text(encoding="utf-8")
        self.assertEqual(pmi.parse_rows(unrelated + "\n" + prestige), [])

    def test_columns_are_mapped_from_a_reordered_header(self) -> None:
        text = """\
| Topics | Event/Dates | CFP Close | CFP Open | Location | Conf Name |
| --- | --- | --- | --- | --- | --- |
| AI, Agents | May 7, 2027 | Dec 31, 2026 | Oct 2026 | Seattle, WA | **[Example Conf](https://example.com/)** |
"""
        self.assertEqual(
            pmi.parse_rows(text),
            [{
                "name": "Example Conf",
                "location": "Seattle, WA",
                "cfp_close": "2026-12-31",
                "event_date": "May 7, 2027",
                "topics": "AI, Agents",
                "event_url": "https://example.com/",
                "cfp_url": "",
            }],
        )


class TestManualInputFiles(unittest.TestCase):
    def test_every_file_is_read_recursively_except_root_archived(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            expected = [
                directory / "a.md",
                directory / "b.txt",
                directory / "nested" / "c.md",
            ]
            for path in expected + [directory / "archived" / "old.md"]:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(SAMPLE, encoding="utf-8")
            files = pmi.manual_input_files(directory)
            self.assertEqual(
                [path.relative_to(directory).as_posix() for path in files],
                ["a.md", "b.txt", "nested/c.md"],
            )
            self.assertEqual(set(files), set(expected))

    def test_directory_symlinks_are_followed_without_cycles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            input_dir = root / "input"
            input_dir.mkdir()
            outside = root / "outside"
            outside.mkdir()
            (outside / "manual.md").write_text(SAMPLE, encoding="utf-8")
            (input_dir / "current").symlink_to(outside, target_is_directory=True)
            (outside / "back").symlink_to(input_dir, target_is_directory=True)

            files = pmi.manual_input_files(input_dir)

            self.assertEqual(
                [path.relative_to(input_dir).as_posix() for path in files],
                ["current/manual.md"],
            )

    def test_unreadable_subdirectory_aborts_collection(self) -> None:
        if os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0):
            self.skipTest("directory permissions cannot reliably deny access")
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            denied = directory / "denied"
            denied.mkdir()
            (denied / "manual.md").write_text(SAMPLE, encoding="utf-8")
            denied.chmod(0)
            try:
                with self.assertRaises(PermissionError):
                    pmi._collect_cfps(directory)
            finally:
                denied.chmod(0o700)

    def test_empty_directory_returns_no_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(pmi.manual_input_files(Path(tmp)), [])

    def test_archived_files_do_not_abort_collection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / "archived").mkdir()
            (directory / "archived" / "binary.dat").write_bytes(b"\xff")
            self.assertEqual(pmi._collect_cfps(directory), [])

    def test_cli_reports_missing_input_instead_of_traceback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing"
            with mock.patch.object(
                sys, "argv", ["x", "--input", str(missing), "--out", str(Path(tmp) / "data")]
            ):
                self.assertEqual(pmi.main(), 1)


class TestCollectCfps(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.input_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_returns_normalized_cfps_without_writing_notes(self) -> None:
        (self.input_dir / "manual.md").write_text("""\
| Conf Name | Location | CFP Open | CFP Close | Event/Dates | Topics |
| --- | --- | --- | --- | --- | --- |
| Dateless Conference | Online | Oct 2026 | Dec 2026 / Unstated | Spring 2027 | AI, Agents |
| Impossible Date | London, UK | Oct 2026 | Early 2027 | Feb 31, 2027 | AI |
""", encoding="utf-8")
        with (
            mock.patch("cfp_writer.upsert_counted") as upsert_counted,
            mock.patch("cfp_writer.upsert") as upsert,
        ):
            cfps = pmi._collect_cfps(self.input_dir)

        upsert_counted.assert_not_called()
        upsert.assert_not_called()
        self.assertEqual(len(cfps), 2)
        self.assertTrue(all(isinstance(cfp, CFP) for cfp in cfps))
        self.assertIsNone(cfps[0].event_date)
        self.assertIsNone(cfps[1].event_date)
        self.assertEqual(cfps[0].event_date_value, "TBA")
        self.assertEqual(cfps[1].event_date_value, "TBA")
        self.assertIsNone(cfps[0].cfp_close)
        self.assertEqual(cfps[0].cfp_close_value, "Dec 2026")
        self.assertEqual(cfps[1].cfp_close_value, "Early 2027")
        self.assertEqual(cfps[0].topics, ("AI", "Agents"))
        self.assertEqual(cfps[0].source, "manual")
        self.assertIsNone(cfps[0].country)

    def test_collection_can_bypass_configured_topic_filters(self) -> None:
        (self.input_dir / "manual.md").write_text(SAMPLE, encoding="utf-8")
        with mock.patch.object(config, "IGNORE_TOPICS", ["qcon"]):
            filtered = pmi._collect_cfps(self.input_dir)
            unfiltered = pmi._collect_cfps(self.input_dir, apply_filters=False)

        self.assertNotIn("QCon London 2027", {cfp.name for cfp in filtered})
        self.assertIn("QCon London 2027", {cfp.name for cfp in unfiltered})
        self.assertEqual(len(unfiltered), len(filtered) + 1)

    def test_legacy_free_text_year_keeps_identity_and_curation_with_tba_date(self) -> None:
        (self.input_dir / "manual.md").write_text("""\
| Conf Name | Location | CFP Open | CFP Close | Event/Dates | Topics |
| --- | --- | --- | --- | --- | --- |
| Example Conf | Online | Oct 2026 | Unstated | Spring 2027 | AI |
""", encoding="utf-8")
        cfps = pmi._collect_cfps(self.input_dir)

        self.assertEqual(len(cfps), 1)
        current = cfps[0]
        self.assertIsNone(current.event_date)
        self.assertEqual(current.event_date_value, "TBA")
        self.assertIsNone(current.cfp_close)
        self.assertEqual(current.cfp_close_value, "Unstated")
        self.assertIsNone(current.cfp_url)
        self.assertEqual(current.metadata["_legacy_event_year"], "2027")

        data = self.input_dir / "data"
        legacy = replace(current, event_date_text="Spring 2027")
        self.assertEqual(writer.upsert(data, legacy, today="2026-11-01"), "new")
        legacy_path = data / "2027/2027_example-conf.md"
        self.assertTrue(legacy_path.is_file())
        legacy_path.write_text(
            legacy_path.read_text(encoding="utf-8")
            .replace("status: new", "status: shortlisted")
            .replace("updated:", "priority_reason: strong lineup\nupdated:", 1)
            .replace("_Add notes here._", "Keep this curation."),
            encoding="utf-8",
        )

        result = reconcile_cfps(data, {"manual": [current]}, today="2026-11-12")

        self.assertEqual(result.summaries["manual"]["updated"], 1)
        self.assertEqual(result.produced, {"2027/2027_example-conf.md"})
        self.assertEqual(result.superseded, set())
        self.assertFalse((data / "misc/example-conf.md").exists())
        fm, body = writer._read_frontmatter(legacy_path)
        self.assertEqual(fm["event_date"], "TBA")
        self.assertEqual(fm["status"], "shortlisted")
        self.assertEqual(fm["priority_reason"], "strong lineup")
        self.assertIn("Keep this curation.", body)
        self.assertNotIn("Spring 2027", legacy_path.read_text(encoding="utf-8"))

        second = reconcile_cfps(data, {"manual": [current]}, today="2026-11-13")
        self.assertEqual(second.summaries["manual"]["unchanged"], 1)

    def test_broad_watchlist_keeps_closed_candidate_and_status(self) -> None:
        (self.input_dir / "manual.md").write_text(
            "- [Past](https://past.example/)\n", encoding="utf-8"
        )
        result = pmi.watchlist.CfpResult(
            "Past Conf",
            "https://past.example/",
            cfp_url="https://past.example/cfp",
            cfp_close="2020-01-01",
            closed=True,
        )
        with mock.patch.object(pmi.watchlist, "resolve", return_value=result) as resolve:
            cfps = pmi._collect_cfps(self.input_dir, apply_filters=False)

        self.assertTrue(resolve.call_args.kwargs["include_closed"])
        self.assertEqual(len(cfps), 1)
        self.assertEqual(cfps[0].cfp_url, "https://past.example/cfp")
        self.assertEqual(cfps[0].cfp_close, datetime.date(2020, 1, 1))
        self.assertEqual(cfps[0].cfp_close_value, "2020-01-01")
        self.assertTrue(cfps[0].metadata["closed"])

    def test_watchlist_failure_raises_without_calling_note_writer(self) -> None:
        (self.input_dir / "manual.md").write_text(
            SAMPLE + "\n- [Down](https://down.example/)\n", encoding="utf-8"
        )
        failed = pmi.watchlist.CfpResult(
            "Down", "https://down.example/", error="TimeoutError", failed=True
        )
        with (
            mock.patch.object(pmi.watchlist, "resolve", return_value=failed),
            mock.patch("cfp_writer.upsert_counted") as upsert_counted,
            mock.patch("cfp_writer.upsert") as upsert,
        ):
            with self.assertRaisesRegex(RuntimeError, "Down.*TimeoutError"):
                pmi._collect_cfps(self.input_dir)

        upsert_counted.assert_not_called()
        upsert.assert_not_called()

    def test_missing_input_directory_raises(self) -> None:
        missing = self.input_dir / "missing"
        with self.assertRaisesRegex(FileNotFoundError, "input directory not found"):
            pmi._collect_cfps(missing)


class TestManualInputSource(unittest.TestCase):
    def test_get_cfps_forwards_context_and_returns_typed_cfps(self) -> None:
        context = SourceContext(
            cache=Path("cache"), input_dir=Path("input"), offline=True
        )
        source = pmi.ManualInputSource(context)
        filters = CFPFilters(
            as_of=datetime.date(2026, 11, 24), apply_source_filters=True
        )
        collected = [
            CFP(
                name="Manual Conf",
                source="manual",
                cfp_close=datetime.date(2026, 12, 1),
            )
        ]

        with mock.patch.object(pmi, "_collect_cfps", return_value=collected) as collect_cfps:
            cfps = source.get_cfps(filters)

        self.assertEqual(source.name, "manual")
        self.assertIs(source.context, context)
        collect_cfps.assert_called_once_with(
            context.input_dir,
            cache=context.cache,
            today=filters.as_of,
            offline=True,
            apply_filters=True,
        )
        self.assertEqual(len(cfps), 1)
        self.assertEqual(cfps[0].name, "Manual Conf")
        self.assertEqual(cfps[0].source, "manual")
        self.assertEqual(cfps[0].cfp_close, datetime.date(2026, 12, 1))

    def test_current_filters_keep_manual_table_close_before_cutoff(self) -> None:
        source = pmi.ManualInputSource(SourceContext(Path("cache"), Path("input")))
        filters = CFPFilters.current(
            datetime.date(2026, 11, 24), datetime.date(2026, 11, 1)
        )
        collected = [
            CFP(
                name="Active manual CFP",
                source="manual",
                cfp_close=datetime.date(2026, 1, 1),
            )
        ]
        with mock.patch.object(pmi, "_collect_cfps", return_value=collected):
            cfps = source.get_cfps(filters)
        self.assertEqual(len(cfps), 1)
        self.assertEqual(cfps[0].cfp_close, datetime.date(2026, 1, 1))


class TestWatchlistEndToEnd(unittest.TestCase):
    """The manual CLI processes the checklist via a pre-seeded HTML cache, offline."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.input_dir = self.root / "input"
        self.input_dir.mkdir()
        self.out = self.root / "data"
        self.cache = self.root / "cache"
        self.cache.mkdir()
        shutil.copy(ROOT / "input" / "gmail1.md", self.input_dir / "gmail1.md")
        shutil.copy(ROOT / "input" / "conferences-to-check.md", self.input_dir / "conferences-to-check.md")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def cache_page(self, url: str, fixture: str) -> None:
        import hashlib

        target = self.cache / (hashlib.sha256(url.encode()).hexdigest()[:20] + ".html")
        target.write_text(
            (ROOT / "tests" / "fixtures" / "watchlist" / fixture).read_text(encoding="utf-8"),
            encoding="utf-8",
        )

    def run_cli(self) -> subprocess.CompletedProcess:
        return run_manual_cli(
            [
                "--out", str(self.out), "--input", str(self.input_dir),
                "--cache", str(self.cache), "--offline",
            ],
            cwd=str(ROOT),
        )

    def test_writes_table_and_discovered_notes_offline(self) -> None:
        self.cache_page("https://ai.engineer/", "no-cfp.html")
        self.cache_page("https://www.humanx.co/", "humanx-site.html")
        self.cache_page("https://www.humanx.co/europe/become-a-speaker", "humanx-speaker.html")
        self.cache_page("https://newyork.theaisummit.com/", "aisummit-site.html")
        self.cache_page("https://newyork.theaisummit.com/conference-speakers/call-for-papers/", "aisummit-cfp.html")
        proc = self.run_cli()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("watchlist: 2 CFP link(s) found, 1 unresolved", proc.stdout)
        self.assertIn("found 7 (new 7, updated 0, unchanged 0)", proc.stdout)
        human = self.out / "2027/2027_humanx-amsterdam-2027.md"
        self.assertTrue(human.is_file())
        self.assertIn("event_date: 2027-09-20", human.read_text())
        summit = self.out / "2026/2026_the-ai-summit-new-york.md"
        self.assertIn("cfp_close: Unstated", summit.read_text())

    def test_invalid_today_fails_before_any_fetch_or_write(self) -> None:
        with mock.patch.object(sys, "argv", [
            "x", "--out", str(self.out), "--input", str(self.input_dir),
            "--today", "2026-11-32",
        ]):
            self.assertEqual(pmi.main(), 1)
        self.assertFalse(list(self.out.rglob("*.md")))

    def test_fetch_failure_does_not_write_partial_notes(self) -> None:
        # Only the failing AI Engineer cache when the actual checklist has three
        # sites: one missing page is fatal, rather than a reason to archive notes.
        with (
            mock.patch.object(pmi.watchlist, "resolve", return_value=pmi.watchlist.CfpResult(
                "Down", "https://down.example", error="TimeoutError", failed=True
            )),
            mock.patch.object(sys, "argv", [
                "x", "--out", str(self.out), "--input", str(self.input_dir),
            ]),
        ):
            self.assertEqual(pmi.main(), 1)
        self.assertFalse(list(self.out.rglob("*.md")))


class TestMainEndToEnd(unittest.TestCase):
    def test_processes_every_file_and_skips_archived(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "data"
            input_dir = Path(tmp) / "input"
            input_dir.mkdir()
            shutil.copy(FIX / "input.sample.md", input_dir / "gmail1.md")
            (input_dir / "conferences-to-check.md").write_text("# Nothing selected\n")
            table = """\
| Conf Name | Location | CFP Open | CFP Close | Event/Dates | Topics |
| --- | --- | --- | --- | --- | --- |
| {name} | Online | Jan 2028 | Dec 31, 2027 | May 7, 2028 | AI |
"""
            nested = input_dir / "nested"
            nested.mkdir()
            (nested / "extra.txt").write_text(
                table.format(name="Extra Conference 2028"), encoding="utf-8"
            )
            archived = input_dir / "archived"
            archived.mkdir()
            (archived / "old.md").write_text(
                table.format(name="Archived Conference 2028"), encoding="utf-8"
            )

            proc = run_manual_cli(["--out", str(out), "--input", str(input_dir)])

            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("found 6 (new 6, updated 0, unchanged 0)", proc.stdout)
            notes = sorted(out.rglob("*.md"))
            self.assertEqual(len(notes), 6)
            self.assertEqual(
                {note.relative_to(out).as_posix() for note in notes},
                {
                    "2026/2026-12-31_ai-engineer-europe-2027.md",
                    "2027/2027_agentic-ai-summit-2027.md",
                    "2027/2027_developerweek-2027-ai-devworld.md",
                    "2027/2027_qcon-london-2027.md",
                    "2027/2027_seattle-startup-summit-2027.md",
                    "2027/2027-12-31_extra-conference-2028.md",
                },
            )
            self.assertFalse(list(out.rglob("*archived-conference*")))
            agentic = (out / "2027/2027_agentic-ai-summit-2027.md").read_text(encoding="utf-8")
            self.assertIn("\nevent_name: Agentic AI Summit 2027\n", agentic)
            self.assertNotIn("google.com/url", agentic)
            self.assertIn("source: manual", notes[0].read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
