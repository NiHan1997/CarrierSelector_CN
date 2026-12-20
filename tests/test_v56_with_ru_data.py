"""Run key frozen core tests from ``engine/core/tests/test_v56_end_to_end.py``
with Russian localization data injected via ``ru_recommendations.install_core_data``.

This closes the blind spot left after removing ``engine/presets/ru.json`` in
7.1.1 without modifying any file inside ``engine/core/``.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE_DIR = ROOT / "engine" / "core"
BRIDGE_DIR = ROOT / "engine" / "bridge"
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

import carrier_app  # noqa: E402
import ru_recommendations  # noqa: E402

ru_recommendations.install_core_data(carrier_app)


class RuInjectionSmokeTests(unittest.TestCase):
    def test_ru_data_injected_without_presets_dir(self) -> None:
        self.assertFalse((ROOT / "engine" / "presets").exists())
        self.assertTrue(getattr(carrier_app, "RU_PRESET", None))
        self.assertIn(("250", "01"), carrier_app.OPERATORS)
        self.assertIn(("250", "99"), carrier_app.OPERATORS)
        self.assertTrue(carrier_app.RECOMMENDED)
        self.assertTrue(carrier_app.APN_HELP_RU)


def load_tests(loader: unittest.TestLoader, tests: unittest.TestSuite, pattern: str | None):
    suite = unittest.TestSuite()
    suite.addTests(loader.loadTestsFromTestCase(RuInjectionSmokeTests))
    import tests.test_v56_end_to_end as v56  # type: ignore

    for cls_name in ("V62", "V64Recommendations"):
        cls = getattr(v56, cls_name, None)
        if cls is not None:
            suite.addTests(loader.loadTestsFromTestCase(cls))
    return suite


if __name__ == "__main__":
    unittest.main()
