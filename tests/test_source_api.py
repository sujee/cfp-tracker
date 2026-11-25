#!/usr/bin/env python3
"""Tests for the source contract, coordinator, and registry compatibility."""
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
from source_api import CFPCollection, SourceContext, get_cfps
import sources


def context() -> sources.RunContext:
    return sources.RunContext(
        today=datetime.date(2026, 11, 21),
        cutoff=datetime.date.min,
        cache=ROOT / "cache",
        input_dir=ROOT / "input",
    )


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
        filters = CFPFilters.all(datetime.date(2026, 11, 21))
        result = get_cfps([first, second], filters)
        self.assertEqual([item.source for item in result.cfps], ["first", "second"])
        self.assertEqual(result.errors, {})
        self.assertEqual(result.rows[0]["source"], "first")
        self.assertIs(first.calls[0], filters)

    def test_non_strict_collection_preserves_exception_and_other_rows(self) -> None:
        failure = OSError("offline")
        result = get_cfps(
            [StubSource("good"), StubSource("bad", error=failure)],
            CFPFilters.all(datetime.date(2026, 11, 21)),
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
                CFPFilters.all(datetime.date(2026, 11, 21)),
            )
        self.assertEqual(later.calls, [])

    def test_legacy_collection_input_is_upgraded_to_typed_results(self) -> None:
        collection = CFPCollection(
            {"legacy": [{"name": "Legacy CFP"}]}, {"legacy": "offline"}
        )
        self.assertIsInstance(collection.by_source["legacy"][0], CFP)
        self.assertEqual(collection.by_source["legacy"][0].source, "legacy")
        self.assertIsInstance(collection.errors["legacy"], RuntimeError)
        self.assertEqual(collection.error_messages, {"legacy": "offline"})

    def test_duplicate_source_instances_are_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "duplicate"):
            get_cfps(
                [StubSource("same"), StubSource("same")],
                CFPFilters.all(datetime.date(2026, 11, 21)),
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
            source_context = SourceContext(Path(tmp) / "cache", Path(tmp) / "input")
            for name in sources.SOURCE_NAMES:
                with self.subTest(source=name):
                    source = sources.create_source(name, source_context)
                    self.assertEqual(source.name, name)
                    self.assertTrue(callable(source.get_cfps))

    def test_factory_rejects_a_mismatched_source_name(self) -> None:
        class WrongSource:
            name = "wrong"

            def __init__(self, context):
                self.context = context

        module = mock.Mock()
        module.ManualInputSource = WrongSource
        source_context = SourceContext(cache=Path("cache"), input_dir=Path("input"))
        with mock.patch.object(sources, "load_source", return_value=module):
            with self.assertRaisesRegex(ValueError, "created 'wrong'"):
                sources.create_source("manual", source_context)

    def test_collect_cfps_defaults_to_every_registered_source(self) -> None:
        seen = []

        def collect(source, filters):
            seen.append(source.name)
            self.assertTrue(filters.apply_source_filters)
            return [cfp(source.name)]

        run = context()
        with mock.patch.object(sources._RegisteredSource, "get_cfps", collect):
            result = sources.collect_cfps(run)
        self.assertEqual(seen, list(sources.SOURCE_NAMES))
        self.assertEqual(list(result.by_source), list(sources.SOURCE_NAMES))
        self.assertEqual(len(result.cfps), len(sources.SOURCE_NAMES))

    def test_unfiltered_non_strict_compatibility_wrapper(self) -> None:
        def collect(source, filters):
            self.assertFalse(filters.apply_source_filters)
            self.assertTrue(filters.include_closed)
            if source.name == "cfp.ninja":
                raise OSError("offline")
            return [cfp(source.name)]

        with mock.patch.object(sources._RegisteredSource, "get_cfps", collect):
            result = sources.collect_cfps(
                context(),
                ["developers.events", "cfp.ninja"],
                apply_filters=False,
                strict=False,
            )
        self.assertEqual(len(result.by_source["developers.events"]), 1)
        self.assertEqual(result.by_source["cfp.ninja"], [])
        self.assertEqual(result.error_messages, {"cfp.ninja": "offline"})
        self.assertEqual(result.rows_by_source["cfp.ninja"], [])

    def test_legacy_rows_keep_registry_order_for_explicit_source_order(self) -> None:
        with mock.patch.object(
            sources._RegisteredSource,
            "get_cfps",
            lambda source, filters: [cfp(source.name)],
        ):
            result = sources.collect_cfps(
                context(), ["manual", "developers.events"]
            )
        self.assertEqual(
            [item.source for item in result.cfps],
            ["manual", "developers.events"],
        )
        self.assertEqual(
            [row["source"] for row in result.rows],
            ["developers.events", "manual"],
        )

    def test_non_strict_wrapper_records_an_unknown_source(self) -> None:
        result = sources.collect_cfps(context(), ["missing"], strict=False)
        self.assertEqual(list(result.by_source), ["missing"])
        self.assertIn("unknown CFP source", result.error_messages["missing"])
        self.assertEqual(result.by_source["missing"], [])

    def test_strict_wrapper_rejects_an_unknown_source(self) -> None:
        with self.assertRaisesRegex(ValueError, "unknown CFP source"):
            sources.collect_cfps(context(), ["missing"], strict=True)

    def test_collect_all_remains_a_strict_dict_wrapper(self) -> None:
        with mock.patch.object(
            sources._RegisteredSource,
            "get_cfps",
            lambda source, filters: [cfp(source.name)],
        ):
            result = sources.collect_all(["manual"], context())
        self.assertEqual(result["manual"][0]["source"], "manual")
        self.assertIsInstance(result["manual"][0], dict)


if __name__ == "__main__":
    unittest.main(verbosity=2)
