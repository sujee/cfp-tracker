#!/usr/bin/env python3
"""Tests for the typed academic source-class wrappers."""
from __future__ import annotations

import datetime
import importlib.util
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cfp import CFP, CFPFilters  # noqa: E402
from source_api import SourceContext  # noqa: E402

ADAPTERS = (
    (
        "process-realtime-embedded-conferences.py",
        "RealtimeEmbeddedConferencesSource",
        "realtime-embedded-conferences",
    ),
    ("process-ieee-ras.py", "IeeeRasSource", "ieee-ras"),
    ("process-ccf-deadlines.py", "CcfDeadlinesSource", "ccf-deadlines"),
)
AS_OF = datetime.date(2026, 11, 24)
CUTOFF = datetime.date(2026, 12, 1)


def load_adapter(script: str):
    name = "test_academic_class_" + script.removesuffix(".py").replace("-", "_")
    spec = importlib.util.spec_from_file_location(name, ROOT / "src" / script)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class TestAcademicSourceClasses(unittest.TestCase):
    def setUp(self) -> None:
        self.context = SourceContext(
            cache=Path("cache"), input_dir=Path("input"), offline=True
        )

    def test_wrappers_forward_context_and_filters_and_return_typed_cfps(self) -> None:
        filters = CFPFilters(
            as_of=AS_OF,
            close_on_or_after=CUTOFF,
            excluded_topics=frozenset({"excluded"}),
            apply_source_filters=True,
        )
        for script, class_name, source_name in ADAPTERS:
            with self.subTest(source=source_name):
                module = load_adapter(script)
                source = getattr(module, class_name)(self.context)
                cfps = [
                    CFP(
                        name="Robotics Conf",
                        source=source_name,
                        cfp_close=datetime.date(2026, 12, 2),
                    ),
                    CFP(name="Excluded Robotics Conf", source=source_name),
                ]
                with mock.patch.object(
                    module, "_collect_cfps", return_value=cfps
                ) as collect:
                    result = source.get_cfps(filters)

                self.assertEqual(source.name, source_name)
                self.assertIs(source.context, self.context)
                collect.assert_called_once_with(
                    CUTOFF,
                    AS_OF,
                    self.context.cache,
                    True,
                    apply_filters=True,
                )
                self.assertEqual(result, [cfps[0]])

    def test_wrappers_use_date_min_without_a_close_cutoff(self) -> None:
        filters = CFPFilters(as_of=AS_OF)
        for script, class_name, source_name in ADAPTERS:
            with self.subTest(source=source_name):
                module = load_adapter(script)
                source = getattr(module, class_name)(self.context)
                with mock.patch.object(
                    module, "_collect_cfps", return_value=[]
                ) as collect:
                    self.assertEqual(source.get_cfps(filters), [])

                collect.assert_called_once_with(
                    datetime.date.min,
                    AS_OF,
                    self.context.cache,
                    True,
                    apply_filters=False,
                )


if __name__ == "__main__":
    unittest.main(verbosity=2)
