"""Unit checks for the event-loop heartbeat and the acceptance floor scan."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".github" / "scripts"))

import accept_artifact  # noqa: E402
import measure_responsiveness as responsiveness  # noqa: E402


class FakeRoot:
    def __init__(self) -> None:
        self.jobs: dict[int, object] = {}
        self.sequence = 0

    def after(self, milliseconds, callback):
        self.sequence += 1
        self.jobs[self.sequence] = callback
        return self.sequence

    def after_cancel(self, job) -> None:
        self.jobs.pop(job, None)


class FakeClock:
    def __init__(self, values) -> None:
        self.values = iter(values)

    def __call__(self) -> float:
        return next(self.values)


def report(stall: float) -> dict:
    zeros = {"median": 0.0, "p95": 0.0, "max": 0.0}
    return {
        "tabs": {"RESET": dict(zeros), "Пакеты": dict(zeros)},
        "transitions": {},
        "post_invalidation": {"RESET": 0.0, "Пакеты": 0.0},
        "feedback_proxy": dict(zeros),
        "dialogs": dict(zeros),
        "update_controls": dict(zeros),
        "heartbeat_stall_max": stall,
    }


class HeartbeatTests(unittest.TestCase):
    def test_unstarted_heartbeat_is_reported_as_not_measured(self):
        heartbeat = responsiveness.Heartbeat(FakeRoot())
        self.assertEqual(heartbeat.stall_ms(), -1.0)

    def test_stop_without_a_tick_is_not_measured(self):
        heartbeat = responsiveness.Heartbeat(
            FakeRoot(), interval_ms=50, clock=FakeClock([0.0, 5.0]))
        heartbeat.start()
        heartbeat.stop()
        self.assertEqual(heartbeat.stall_ms(), -1.0)

    def test_the_blocking_gap_is_measured(self):
        heartbeat = responsiveness.Heartbeat(
            FakeRoot(), interval_ms=50, clock=FakeClock([0.0, 0.10, 0.25]))
        heartbeat.start()
        heartbeat.dispatch()
        heartbeat.stop()
        self.assertEqual(heartbeat.stall_ms(), 100.0)

    def test_the_final_interval_before_stop_is_counted(self):
        heartbeat = responsiveness.Heartbeat(
            FakeRoot(), interval_ms=50, clock=FakeClock([0.0, 0.10, 0.40]))
        heartbeat.start()
        heartbeat.dispatch()
        heartbeat.stop()
        self.assertEqual(heartbeat.stall_ms(), 250.0)

    def test_stop_cancels_the_pending_tick(self):
        root = FakeRoot()
        heartbeat = responsiveness.Heartbeat(root)
        heartbeat.start()
        self.assertTrue(root.jobs)
        heartbeat.stop()
        self.assertFalse(root.jobs)

    def test_evaluate_rejects_an_unmeasured_heartbeat(self):
        config = json.loads(responsiveness.CONFIG.read_text(encoding="utf-8"))
        failures, _ = responsiveness.evaluate(report(-1.0), config, "ci")
        self.assertIn(responsiveness.UNMEASURED_STALL, failures)

    def test_evaluate_gates_the_measured_stall(self):
        config = json.loads(responsiveness.CONFIG.read_text(encoding="utf-8"))
        failures, _ = responsiveness.evaluate(report(1501.0), config, "ci")
        self.assertTrue(any("event loop stall" in item for item in failures))
        failures, _ = responsiveness.evaluate(report(100.0), config, "ci")
        self.assertFalse(any("event loop stall" in item for item in failures))


class BudgetPolicyTests(unittest.TestCase):
    def test_required_policy_fails_on_overruns(self):
        self.assertEqual(responsiveness.policy_exit_code([], "required"), 0)
        self.assertEqual(
            responsiveness.policy_exit_code(["Пакеты: median 500 ms > 300 ms"], "required"), 1)

    def test_informational_policy_records_overruns(self):
        self.assertEqual(
            responsiveness.policy_exit_code(["Пакеты: median 500 ms > 300 ms"], "informational"), 0)

    def test_a_broken_measurement_is_fatal_in_every_policy(self):
        self.assertEqual(
            responsiveness.policy_exit_code([responsiveness.UNMEASURED_STALL], "informational"), 1)
        self.assertEqual(
            responsiveness.policy_exit_code([responsiveness.UNMEASURED_STALL], "required"), 1)


FAT_LISTING = """/bin/ls (architecture x86_64):
\t/usr/lib/libSystem.B.dylib (compatibility version 1.0.0, current version 1.0.0)
/bin/ls (architecture arm64):
\t@rpath/libExample.dylib (compatibility version 1.0.0, current version 1.0.0)
"""

THIN_LISTING = """/tmp/binary:
\t/usr/lib/libSystem.B.dylib (compatibility version 1.0.0, current version 1.0.0)
\t/opt/homebrew/lib/libssl.dylib (compatibility version 3.0.0, current version 3.0.0)
"""

FAT_LOAD = """binary (architecture arm64):
      cmd LC_BUILD_VERSION
  cmdsize 32
    minos 11.0
      sdk 15.0
      cmd LC_RPATH
  cmdsize 32
     path @executable_path/../Frameworks (offset 12)
binary (architecture x86_64):
      cmd LC_BUILD_VERSION
  cmdsize 32
    minos 11.0
      sdk 15.0
"""

FLOOR_LOAD = """binary (architecture arm64):
      cmd LC_BUILD_VERSION
  cmdsize 32
    minos 11.0
binary (architecture x86_64):
      cmd LC_BUILD_VERSION
  cmdsize 32
    minos 15.0
"""

MISSING_VERSION_LOAD = """binary (architecture arm64):
      cmd LC_BUILD_VERSION
  cmdsize 32
    minos 11.0
binary (architecture x86_64):
      cmd LC_UUID
  cmdsize 24
"""


class OtoolParsingTests(unittest.TestCase):
    def test_fat_and_thin_sections_are_separated(self):
        fat = accept_artifact.otool_sections(FAT_LISTING)
        self.assertEqual([arch for arch, _ in fat], ["x86_64", "arm64"])
        thin = accept_artifact.otool_sections(THIN_LISTING)
        self.assertEqual([arch for arch, _ in thin], ["default"])

    def test_dependencies_skip_install_names(self):
        self.assertEqual(
            accept_artifact.dependencies_from(FAT_LISTING),
            ["/usr/lib/libSystem.B.dylib", "@rpath/libExample.dylib"])
        self.assertEqual(
            accept_artifact.dependencies_from(THIN_LISTING),
            ["/usr/lib/libSystem.B.dylib", "/opt/homebrew/lib/libssl.dylib"])

    def test_rpaths_and_versions_are_read_per_architecture(self):
        self.assertEqual(
            accept_artifact.rpaths_from(FAT_LOAD),
            {"arm64": ["@executable_path/../Frameworks"], "x86_64": []})
        self.assertEqual(
            accept_artifact.minimum_versions_from(FLOOR_LOAD),
            {"arm64": [(11, 0, 0)], "x86_64": [(15, 0, 0)]})


class MachoInspectionTests(unittest.TestCase):
    def test_framework_and_rpath_are_accepted(self):
        problems, floors = accept_artifact.inspect_macho(
            "Contents/MacOS/binary", 0, FAT_LISTING, 0, FAT_LOAD)
        self.assertEqual(problems, [])
        self.assertEqual(floors, [])

    def test_a_newer_slice_floor_is_reported(self):
        problems, floors = accept_artifact.inspect_macho(
            "binary", 0, THIN_LISTING, 0, FLOOR_LOAD)
        self.assertEqual(floors, ["binary [x86_64] 15.0.0"])

    def test_otool_failures_are_reported(self):
        problems, _ = accept_artifact.inspect_macho("binary", 1, "", 1, "")
        self.assertIn("binary: otool -L failed", problems)
        self.assertIn("binary: otool -l failed", problems)

    def test_a_slice_without_a_minimum_version_is_reported(self):
        problems, _ = accept_artifact.inspect_macho(
            "binary", 0, THIN_LISTING, 0, MISSING_VERSION_LOAD)
        self.assertIn("binary [x86_64]: no minimum macOS version", problems)

    def test_homebrew_dependency_and_rpath_are_reported(self):
        problems, _ = accept_artifact.inspect_macho(
            "binary", 0, THIN_LISTING, 0, FAT_LOAD)
        self.assertIn(
            "binary -> /opt/homebrew/lib/libssl.dylib", problems)
        self.assertNotIn(
            "binary [arm64] rpath @executable_path/../Frameworks", problems)
        load = """binary (architecture arm64):
      cmd LC_RPATH
  cmdsize 32
     path /opt/homebrew/lib (offset 12)
"""
        problems, _ = accept_artifact.inspect_macho("binary", 0, THIN_LISTING, 0, load)
        self.assertIn("binary [arm64] rpath /opt/homebrew/lib", problems)

    def test_versions_are_padded_for_comparison(self):
        self.assertEqual(accept_artifact.version_tuple("11.0"), (11, 0, 0))
        self.assertEqual(accept_artifact.version_tuple("15.0.0"), (15, 0, 0))
        self.assertEqual(accept_artifact.MACOS_FLOOR, (11, 0, 0))
        self.assertGreater(accept_artifact.version_tuple("15.0.0"),
                           accept_artifact.MACOS_FLOOR)
        self.assertFalse(accept_artifact.version_tuple("11.0") >
                         accept_artifact.MACOS_FLOOR)

    def test_macho_magic_detection(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            binary = directory / "binary"
            binary.write_bytes(b"\xcf\xfa\xed\xfe" + bytes(60))
            self.assertTrue(accept_artifact.is_macho(binary))
            text = directory / "text"
            text.write_text("plain text")
            self.assertFalse(accept_artifact.is_macho(text))


if __name__ == "__main__":
    unittest.main()
