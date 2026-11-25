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
            apply_source_filters=True,
        )
        for script, class_name, source_name in ADAPTERS:
            with self.subTest(source=source_name):
                module = load_adapter(script)
                source = getattr(module, class_name)(self.context)
                rows = [{"name": "Robotics Conf", "cfp_close": "2026-12-02"}]
                with mock.patch.object(
                    module, "collect_rows", return_value=rows
                ) as collect_rows:
                    cfps = source.get_cfps(filters)

                self.assertEqual(source.name, source_name)
                self.assertIs(source.context, self.context)
                collect_rows.assert_called_once_with(
                    CUTOFF,
                    AS_OF,
                    self.context.cache,
                    True,
                    apply_filters=True,
                )
                self.assertEqual(len(cfps), 1)
                self.assertIsInstance(cfps[0], CFP)
                self.assertEqual(cfps[0].name, "Robotics Conf")
                self.assertEqual(cfps[0].source, source_name)

    def test_wrappers_use_date_min_without_a_close_cutoff(self) -> None:
        filters = CFPFilters(as_of=AS_OF)
        for script, class_name, source_name in ADAPTERS:
            with self.subTest(source=source_name):
                module = load_adapter(script)
                source = getattr(module, class_name)(self.context)
                with mock.patch.object(
                    module, "collect_rows", return_value=[]
                ) as collect_rows:
                    self.assertEqual(source.get_cfps(filters), [])

                collect_rows.assert_called_once_with(
                    datetime.date.min,
                    AS_OF,
                    self.context.cache,
                    True,
                    apply_filters=False,
                )


if __name__ == "__main__":
    unittest.main(verbosity=2)
