#!/usr/bin/env python3
"""Tests for the source contract, coordinator, and source registry."""
from __future__ import annotations

import datetime
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cfp import CFP, CFPFilters
from source_api import SourceContext, get_cfps
import sources


TODAY = datetime.date(2026, 11, 21)


def cfp(source: str, name: str = "Example") -> CFP:
    return CFP(
        name=name,
        source=source,
        cfp_url="https://event.example/cfp",
        cfp_close=datetime.date(2027, 1, 1),
    )


class StubSource:
    def __init__(self, name: str, result=None, error: Exception | None = None):
        self.name = name
        self.result = result if result is not None else [cfp(name)]
        self.error = error
        self.calls = []

    def get_cfps(self, filters: CFPFilters) -> list[CFP]:
        self.calls.append(filters)
        if self.error:
            raise self.error
        return self.result


class SourceCoordinatorTest(unittest.TestCase):
    def test_typed_collection_flattens_in_source_order(self) -> None:
        first = StubSource("first")
        second = StubSource("second")
        filters = CFPFilters.all(TODAY)
        result = get_cfps([first, second], filters)
        self.assertEqual([item.source for item in result.cfps], ["first", "second"])
        self.assertEqual(result.errors, {})
        self.assertIs(first.calls[0], filters)

    def test_non_strict_collection_preserves_exception_and_other_rows(self) -> None:
        failure = OSError("offline")
        result = get_cfps(
            [StubSource("good"), StubSource("bad", error=failure)],
            CFPFilters.all(TODAY),
            strict=False,
        )
        self.assertEqual([item.source for item in result.cfps], ["good"])
        self.assertEqual(result.by_source["bad"], [])
        self.assertIs(result.errors["bad"], failure)
        self.assertEqual(result.error_messages, {"bad": "offline"})
        with self.assertRaisesRegex(RuntimeError, "bad") as caught:
            result.raise_for_errors()
        self.assertIs(caught.exception.__cause__, failure)

    def test_strict_collection_stops_at_first_error(self) -> None:
        failure = ValueError("bad")
        later = StubSource("later")
        with self.assertRaisesRegex(ValueError, "bad"):
            get_cfps(
                [StubSource("bad", error=failure), later],
                CFPFilters.all(TODAY),
            )
        self.assertEqual(later.calls, [])

    def test_duplicate_source_instances_are_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "duplicate"):
            get_cfps(
                [StubSource("same"), StubSource("same")],
                CFPFilters.all(TODAY),
            )


class SourceRegistryTest(unittest.TestCase):
    def test_registry_includes_every_general_and_academic_source(self) -> None:
        self.assertEqual(sources.SOURCE_NAMES, (
            "developers.events", "cfp.ninja", "python-deadlines", "agentconfs",
            "confs.tech", "adato-tracker", "open-tech-cfps",
            "realtime-embedded-conferences", "ieee-ras", "ccf-deadlines", "manual",
        ))

    def test_every_registration_constructs_the_common_source_contract(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            context = SourceContext(Path(tmp) / "cache", Path(tmp) / "input")
            for name in sources.SOURCE_NAMES:
                with self.subTest(source=name):
                    source = sources.create_source(name, context)
                    self.assertEqual(source.name, name)
                    self.assertTrue(callable(source.get_cfps))

    def test_factory_rejects_a_mismatched_source_name(self) -> None:
        class WrongSource:
            name = "wrong"

            def __init__(self, context):
                self.context = context

        module = mock.Mock()
        module.ManualInputSource = WrongSource
        context = SourceContext(cache=Path("cache"), input_dir=Path("input"))
        with mock.patch.object(sources, "load_source", return_value=module):
            with self.assertRaisesRegex(ValueError, "created 'wrong'"):
                sources.create_source("manual", context)

    def test_registered_sources_default_to_the_full_registry(self) -> None:
        context = SourceContext(cache=Path("cache"), input_dir=Path("input"))
        selected = sources.registered_sources(context)
        self.assertEqual([source.name for source in selected], list(sources.SOURCE_NAMES))
        self.assertTrue(all(source.context is context for source in selected))

    def test_non_strict_collection_records_an_unknown_source(self) -> None:
        context = SourceContext(cache=Path("cache"), input_dir=Path("input"))
        result = get_cfps(
            sources.registered_sources(context, ["missing"]),
            CFPFilters.all(TODAY),
            strict=False,
        )
        self.assertEqual(result.by_source["missing"], [])
        self.assertIn("unknown CFP source", result.error_messages["missing"])

    def test_strict_collection_rejects_an_unknown_source(self) -> None:
        context = SourceContext(cache=Path("cache"), input_dir=Path("input"))
        with self.assertRaisesRegex(ValueError, "unknown CFP source"):
            get_cfps(
                sources.registered_sources(context, ["missing"]),
                CFPFilters.all(TODAY),
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
