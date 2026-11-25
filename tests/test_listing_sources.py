#!/usr/bin/env python3
"""Tests for typed structured event-listing adapters."""
from __future__ import annotations

import datetime
import importlib.util
import json
import sys
import tempfile
import unittest
import yaml
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "listings"
sys.path.insert(0, str(ROOT / "src"))

import config
from cfp import CFP, CFPFilters
from source_api import SourceContext

ADAPTERS = (
    "process-agentconfs.py",
    "process-realtime-embedded-conferences.py",
    "process-ieee-ras.py",
    "process-ccf-deadlines.py",
)
CACHE_FILES = {
    "process-agentconfs.py": "agentconfs-events.json",
    "process-realtime-embedded-conferences.py": "realtime-embedded-conferences.json",
    "process-ieee-ras.py": "ieee-ras-deadlines.ics",
    "process-ccf-deadlines.py": "ccf-deadlines-allconf.json",
}
TODAY = datetime.date(2026, 11, 18)


def load_adapter(script: str):
    name = "test_listing_" + script.removesuffix(".py").replace("-", "_")
    spec = importlib.util.spec_from_file_location(name, ROOT / "src" / script)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class TestStructuredListings(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cache = Path(self.tmp.name) / "cache"
        self.cache.mkdir()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def seed(self, script: str) -> None:
        filename = CACHE_FILES[script]
        shutil_source = FIXTURES / filename
        (self.cache / filename).write_text(shutil_source.read_text(encoding="utf-8"), encoding="utf-8")

    def cfps(self, script: str, apply_filters: bool = True) -> list[CFP]:
        module = load_adapter(script)
        self.seed(script)
        return module._collect_cfps(
            TODAY, TODAY, self.cache, offline=True, apply_filters=apply_filters
        )

    def test_agentconfs_keeps_only_current_speaking_robotics_calls(self) -> None:
        cfps = self.cfps("process-agentconfs.py")
        self.assertEqual([cfp.name for cfp in cfps], ["Embedded Vision Summit 2027"])
        cfp = cfps[0]
        self.assertEqual(cfp.cfp_close, datetime.date(2026, 11, 21))
        self.assertEqual(cfp.event_date, datetime.date(2027, 2, 2))
        self.assertEqual(cfp.event_type, "summit")
        self.assertEqual(cfp.country, "USA")
        self.assertEqual(cfp.location, "San Francisco, USA")

    def test_automatic_drops_estimates_and_old_records(self) -> None:
        cfps = self.cfps("process-realtime-embedded-conferences.py")
        self.assertEqual({cfp.name for cfp in cfps}, {"RSS 2027", "IROS 2027"})
        by_name = {cfp.name: cfp for cfp in cfps}
        self.assertEqual(by_name["RSS 2027"].cfp_url, "https://roboticsconference.org/information/cfp/")
        self.assertEqual(by_name["RSS 2027"].cfp_close, datetime.date(2026, 12, 4))
        self.assertEqual(by_name["IROS 2027"].event_date, datetime.date(2027, 9, 26))
        self.assertNotIn("TAROS 2027", by_name)

    def test_ieee_ras_parses_each_deadline_vevent(self) -> None:
        cfps = self.cfps("process-ieee-ras.py")
        self.assertEqual(
            [cfp.cfp_close for cfp in cfps],
            [datetime.date(2026, 12, 1), datetime.date(2027, 2, 5)],
        )
        self.assertEqual(
            cfps[0].name,
            "ARSO: 2027 IEEE International Conference on Advanced Robotics and its Social Impacts (ARSO)",
        )
        self.assertIsNone(cfps[0].event_date)
        self.assertEqual(cfps[0].event_date_value, "TBA")
        self.assertEqual(cfps[0].location, "—")

    def test_ccf_keeps_rounds_separate_without_mixing_initial_submission(self) -> None:
        cfps = self.cfps("process-ccf-deadlines.py")
        self.assertEqual(len(cfps), 4)
        by_name = {cfp.name: cfp for cfp in cfps}
        self.assertEqual(len([name for name in by_name if name.startswith("IROS 2027")]), 1)
        self.assertEqual(len([name for name in by_name if name.startswith("RSS 2027")]), 3)
        self.assertFalse(any(name.startswith("AAAI") for name in by_name))
        stage_one = next(name for name in by_name if "Stage 1" in name and "(submission:" in name)
        self.assertNotIn("rebuttal", stage_one.casefold())
        self.assertEqual(by_name[stage_one].event_date, datetime.date(2027, 7, 6))
        self.assertTrue(any("(rebuttal:" in name for name in by_name))
        self.assertTrue(any("(decision:" in name for name in by_name))

    def test_ccf_abstract_and_submission_have_independent_identities(self) -> None:
        module = load_adapter("process-ccf-deadlines.py")
        edition = {
            "timeline": [{
                "abstract_deadline": "2027-01-15 23:59:59",
                "deadline": "2027-01-20 23:59:59",
                "comment": "Main round",
            }],
            "timezone": "AoE",
        }
        rounds = module._rounds(edition, TODAY)
        self.assertEqual([stage for stage, _comment, _close, _text in rounds], ["abstract", "submission"])
        self.assertEqual(rounds[0][2], datetime.date(2027, 1, 15))
        self.assertEqual(rounds[1][2], datetime.date(2027, 1, 20))
        self.assertTrue(all(close_text.endswith("AoE") for _stage, _comment, _close, close_text in rounds))

    def test_agentconfs_broad_mode_keeps_non_robotics_academic_and_robocon(self) -> None:
        cfps = self.cfps("process-agentconfs.py", apply_filters=False)
        by_name = {cfp.name: cfp for cfp in cfps}
        self.assertEqual(
            set(by_name),
            {
                "Embedded Vision Summit 2027",
                "RSS 2027",
                "RoboCon 2027",
                "General AI Summit 2027",
            },
        )
        self.assertEqual(by_name["General AI Summit 2027"].topics, ("ai-general",))
        self.assertNotIn("physical.ai", by_name["RoboCon 2027"].topics)
        self.assertIn("robotics", by_name["RSS 2027"].topics)

    def test_agentconfs_broad_robot_framework_has_no_synthetic_domain_topics(self) -> None:
        script = "process-agentconfs.py"
        module = load_adapter(script)
        self.seed(script)
        data = json.loads((self.cache / CACHE_FILES[script]).read_text(encoding="utf-8"))
        data["events"].append({
            "name": "Robot Framework Conference 2027",
            "full_name": "Robot Framework Conference and RoboCon",
            "type": "conference",
            "topic_tags": ["test-automation"],
            "cfp_close": "2020-01-01",
            "cfp_url": "https://example.test/robot-framework/cfp",
            "official_url": "https://example.test/robot-framework",
        })
        (self.cache / CACHE_FILES[script]).write_text(json.dumps(data), encoding="utf-8")

        cfps = module._collect_cfps(
            TODAY, TODAY, self.cache, offline=True, apply_filters=False
        )
        cfp = next(cfp for cfp in cfps if cfp.name == "Robot Framework Conference 2027")
        self.assertEqual(cfp.cfp_close, datetime.date(2020, 1, 1))
        self.assertEqual(cfp.topics, ("test-automation",))

    def test_automatic_broad_mode_keeps_archived_and_month_precision(self) -> None:
        cfps = self.cfps(
            "process-realtime-embedded-conferences.py", apply_filters=False
        )
        by_name = {cfp.name: cfp for cfp in cfps}
        self.assertEqual(set(by_name), {"RSS 2027", "IROS 2027", "TAROS 2027", "ICRA 2026"})
        self.assertEqual(by_name["TAROS 2027"].cfp_close, datetime.date(2027, 4, 10))
        self.assertEqual(by_name["ICRA 2026"].cfp_close, datetime.date(2025, 9, 15))

    def test_automatic_broad_non_robotics_rows_have_no_synthetic_domain_topics(self) -> None:
        script = "process-realtime-embedded-conferences.py"
        module = load_adapter(script)
        self.seed(script)
        records = json.loads((self.cache / CACHE_FILES[script]).read_text(encoding="utf-8"))
        records.append({
            "name": "[General AI 2027](https://example.test/ai)",
            "type": "conference",
            "status": "archived",
            "deadline": "2025-01-01",
            "deadline_precision": "month",
            "category": "AI",
        })
        (self.cache / CACHE_FILES[script]).write_text(json.dumps(records), encoding="utf-8")

        cfps = module._collect_cfps(
            TODAY, TODAY, self.cache, offline=True, apply_filters=False
        )
        cfp = next(cfp for cfp in cfps if cfp.name == "General AI 2027")
        self.assertEqual(cfp.topics, ())

    def test_ccf_broad_mode_keeps_aaai_and_historical_rounds(self) -> None:
        cfps = self.cfps("process-ccf-deadlines.py", apply_filters=False)
        self.assertEqual(len(cfps), 5)
        aaai = next(cfp for cfp in cfps if cfp.name.startswith("AAAI 2027"))
        self.assertEqual(aaai.cfp_close, datetime.date(2026, 7, 28))
        self.assertTrue(aaai.cfp_close_text.startswith("2026-07-28"))
        self.assertTrue(aaai.cfp_close_value.startswith("2026-07-28"))
        self.assertEqual(aaai.topics, ())

    def test_ieee_ras_broad_mode_keeps_historical_deadlines(self) -> None:
        cfps = self.cfps("process-ieee-ras.py", apply_filters=False)
        self.assertEqual(len(cfps), 3)
        self.assertEqual(cfps[0].cfp_close, datetime.date(2026, 11, 1))
        self.assertTrue(cfps[0].name.startswith("Old Robotics:"))

    def test_every_adapter_assigns_both_domain_topics(self) -> None:
        for script in ADAPTERS:
            with self.subTest(script=script):
                for cfp in self.cfps(script):
                    self.assertIn("robotics", cfp.topics)
                    self.assertIn("physical.ai", cfp.topics)
                    physical_variants = [
                        topic for topic in cfp.topics
                        if topic.casefold().replace(".", "").replace("-", "").replace(" ", "") == "physicalai"
                    ]
                    self.assertEqual(len(physical_variants), 1)

    def test_every_adapter_can_bypass_configured_topic_filters(self) -> None:
        for script in ADAPTERS:
            with self.subTest(script=script):
                baseline = self.cfps(script)
                ignored_name = baseline[0].name
                with mock.patch.object(config, "IGNORE_TOPICS", [ignored_name]):
                    filtered = self.cfps(script)
                    unfiltered = self.cfps(script, apply_filters=False)
                self.assertNotIn(ignored_name, {cfp.name for cfp in filtered})
                self.assertIn(ignored_name, {cfp.name for cfp in unfiltered})
                for cfp in baseline:
                    self.assertIn(cfp, unfiltered)

    def test_standalone_listing_adapter_writes_note_with_source(self) -> None:
        module = load_adapter("process-agentconfs.py")
        self.seed("process-agentconfs.py")
        out = Path(self.tmp.name) / "data"
        manifest = Path(self.tmp.name) / "manifest.json"
        with mock.patch.object(sys, "argv", [
            "process-agentconfs.py",
            "--out", str(out),
            "--cache", str(self.cache),
            "--manifest", str(manifest),
            "--today", "2026-11-18",
            "--offline",
        ]):
            self.assertEqual(module.main(), 0)
        notes = list(out.rglob("*.md"))
        self.assertEqual(len(notes), 1)
        frontmatter = yaml.safe_load(notes[0].read_text(encoding="utf-8").split("---")[1])
        self.assertEqual(frontmatter["source"], "agentconfs")
        self.assertEqual(frontmatter["cfp_close"], datetime.date(2026, 11, 21))
        self.assertEqual(frontmatter["event_type"], "summit")
        self.assertIn("robotics", frontmatter["topics"])
        self.assertIn("physical.ai", frontmatter["topics"])
        self.assertEqual(yaml.safe_load(manifest.read_text(encoding="utf-8")), [notes[0].relative_to(out).as_posix()])

    def test_domain_topic_variants_are_normalized(self) -> None:
        from listing_source import with_domain_topics

        self.assertEqual(with_domain_topics(["robotics"]), ["robotics", "physical.ai"])
        self.assertEqual(with_domain_topics(["Physical AI", "robotics"]), ["physical.ai", "robotics"])
        self.assertEqual(with_domain_topics(["physical-ai", "robotics", "Physical AI"]), ["physical.ai", "robotics"])


class TestAgentConfsSource(unittest.TestCase):
    def setUp(self) -> None:
        self.module = load_adapter("process-agentconfs.py")
        self.context = SourceContext(
            cache=Path("cache"), input_dir=Path("input"), offline=True
        )
        self.source = self.module.AgentConfsSource(self.context)

    def test_get_cfps_forwards_arguments_and_returns_typed_results(self) -> None:
        cutoff = datetime.date(2026, 11, 1)
        filters = CFPFilters(
            as_of=TODAY,
            close_on_or_after=cutoff,
            excluded_topics=frozenset({"excluded"}),
            apply_source_filters=True,
        )
        cfps = [
            CFP(
                name="Typed Robotics Summit",
                source="agentconfs",
                event_date=datetime.date(2027, 1, 10),
                cfp_close=datetime.date(2026, 12, 1),
                cfp_url="https://example.test/cfp",
            ),
            CFP(name="Excluded Robotics Summit", source="agentconfs"),
        ]
        with mock.patch.object(self.module, "_collect_cfps", return_value=cfps) as collect:
            result = self.source.get_cfps(filters)

        self.assertIs(self.source.context, self.context)
        collect.assert_called_once_with(
            cutoff,
            TODAY,
            self.context.cache,
            offline=True,
            apply_filters=True,
        )
        self.assertEqual(result, [cfps[0]])
        self.assertEqual(result[0].cfp_close, datetime.date(2026, 12, 1))

    def test_get_cfps_defaults_to_the_minimum_cutoff(self) -> None:
        filters = CFPFilters(as_of=TODAY)
        with mock.patch.object(self.module, "_collect_cfps", return_value=[]) as collect:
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
