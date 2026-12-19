"""Regression tests for defects confirmed by the RC4 engineering audit."""
from __future__ import annotations

import asyncio
import gc
import hashlib
import json
import queue
import shutil
import sys
import tempfile
import threading
import time
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import build_native
import carrier_app
import gui_app
from carrier_semantics import bundle_digest
from legacy_fixtures.fake_phone import FakePhone, Sim
from test_gui_backend import FakeCore
from virtual_iphone_bench import VirtualIPhoneBench

IMSI = "250010000000001"
ICCID = "8970100000000000011"


def line(**extra):
    record = {
        "slot": "kOne", "imsi": IMSI, "iccid": ICCID, "mcc": "250", "mnc": "01",
        "product": "iPhone16,1", "hardware": "D83AP",
        "version": "27.2.1", "build": "24B156", "udid": "FAKE-UDID-0001",
        "bundle_identifier": "com.apple.MTS_ru", "bundle_version": "73.0",
    }
    record.update(extra)
    return record


class RecoveryTransactionTests(unittest.TestCase):
    def test_active_generation_survives_new_pending(self):
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch("carrier_app.state_root", return_value=Path(temp)):
            state = line()
            active = Path(temp) / "active-source"
            pending = Path(temp) / "pending-source"
            active.mkdir(); pending.mkdir()
            (active / "carrier.plist").write_bytes(b"active")
            (pending / "carrier.plist").write_bytes(b"pending")
            carrier_app.save_recovery_bundle(state, active, "com.apple.MTS_ru", "73.0")
            before = bundle_digest(carrier_app.recovery_dir(state) / "bundle")
            carrier_app.save_recovery_bundle(state, pending, "com.apple.MTS_ru", "74.0", pending=True)
            self.assertEqual(bundle_digest(carrier_app.recovery_dir(state) / "bundle"), before)
            self.assertTrue((carrier_app.recovery_dir(state) / "pending").is_dir())

    def test_commit_restores_both_generations_when_metadata_write_fails(self):
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch("carrier_app.state_root", return_value=Path(temp)):
            state = line()
            active = Path(temp) / "active-source"
            pending = Path(temp) / "pending-source"
            active.mkdir(); pending.mkdir()
            (active / "carrier.plist").write_bytes(b"active")
            (pending / "carrier.plist").write_bytes(b"pending")
            carrier_app.save_recovery_bundle(state, active, "com.apple.MTS_ru", "73.0")
            carrier_app.save_recovery_bundle(state, pending, "com.apple.MTS_ru", "74.0", pending=True)
            root = carrier_app.recovery_dir(state)
            real = carrier_app.write_receipt
            def write(path, record):
                if path.name == "metadata.json":
                    raise OSError("disk full")
                return real(path, record)
            with mock.patch("carrier_app.write_receipt", side_effect=write):
                with self.assertRaises(OSError):
                    carrier_app.commit_recovery_bundle(state)
            self.assertTrue((root / "bundle" / "carrier.plist").is_file())
            self.assertEqual((root / "bundle" / "carrier.plist").read_bytes(), b"active")
            self.assertTrue((root / "pending" / "carrier.plist").is_file())
            self.assertEqual((root / "pending" / "carrier.plist").read_bytes(), b"pending")
            carrier_app.commit_recovery_bundle(state)
            self.assertEqual((root / "bundle" / "carrier.plist").read_bytes(), b"pending")
            self.assertFalse((root / "pending").exists())


class RecoveryPathSafetyTests(unittest.TestCase):
    def _setup(self, root):
        state = line()
        active = root / "active-source"; pending = root / "pending-source"
        active.mkdir(); pending.mkdir()
        (active / "carrier.plist").write_bytes(b"active")
        (pending / "carrier.plist").write_bytes(b"pending")
        with mock.patch("carrier_app.state_root", return_value=root):
            carrier_app.save_recovery_bundle(state, active, "com.apple.MTS_ru", "73.0")
            carrier_app.save_recovery_bundle(state, pending, "com.apple.MTS_ru", "74.0", pending=True)
            return carrier_app.recovery_dir(state)

    def test_malicious_metadata_version_cannot_delete_outside_archive(self):
        import os
        for kind in ("absolute", "relative"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as temp, \
                    mock.patch("carrier_app.state_root", return_value=Path(temp)):
                state = line()
                root = self._setup(Path(temp))
                victim = Path(temp) / "victim"
                victim.mkdir(); (victim / "keep.txt").write_text("keep", encoding="utf-8")
                metadata = root / "metadata.json"
                record = json.loads(metadata.read_text(encoding="utf-8"))
                record["version"] = (str(victim) if kind == "absolute"
                                     else os.path.relpath(victim, root / "archive"))
                metadata.write_text(json.dumps(record), encoding="utf-8")
                carrier_app.commit_recovery_bundle(state)
                self.assertEqual((victim / "keep.txt").read_text(encoding="utf-8"), "keep")
                self.assertEqual((root / "archive" / "previous" / "carrier.plist").read_bytes(), b"active")
                self.assertEqual((root / "bundle" / "carrier.plist").read_bytes(), b"pending")

    def test_symlinked_archive_directory_is_rejected_without_deleting(self):
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch("carrier_app.state_root", return_value=Path(temp)):
            state = line()
            root = self._setup(Path(temp))
            victim = Path(temp) / "victim"
            victim.mkdir(); (victim / "73.0").mkdir()
            (victim / "73.0" / "keep.txt").write_text("keep", encoding="utf-8")
            (root / "archive").symlink_to(victim, target_is_directory=True)
            with self.assertRaises(carrier_app.BuildError):
                carrier_app.commit_recovery_bundle(state)
            self.assertEqual((victim / "73.0" / "keep.txt").read_text(encoding="utf-8"), "keep")

    def test_journal_for_sanitized_previous_archive_is_replayed(self):
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch("carrier_app.state_root", return_value=Path(temp)):
            state = line()
            root = self._setup(Path(temp))
            archive = root / "archive" / "previous"
            archive.parent.mkdir(parents=True)
            (root / "bundle").rename(archive)
            (root / "pending").rename(root / "bundle")
            carrier_app._write_recovery_journal(root, "pending-moved", archive)
            carrier_app.load_recovery_bundle(state)
            self.assertEqual((root / "bundle" / "carrier.plist").read_bytes(), b"active")
            self.assertEqual((root / "pending" / "carrier.plist").read_bytes(), b"pending")
            self.assertFalse((root / "commit-journal.json").exists())

    def test_malicious_journal_archive_path_is_rejected(self):
        for bad in ("/tmp/outside", "../outside", "archive/../outside",
                    "archive/sub/../../outside", "C:\\outside"):
            with self.subTest(bad=bad), tempfile.TemporaryDirectory() as temp, \
                    mock.patch("carrier_app.state_root", return_value=Path(temp)):
                state = line()
                root = self._setup(Path(temp))
                victim = Path(temp) / "victim"
                victim.mkdir(); (victim / "keep.txt").write_text("keep", encoding="utf-8")
                journal = root / "commit-journal.json"
                journal.write_text(json.dumps({
                    "format": 1, "state": "pending-moved", "archive": bad,
                }), encoding="utf-8")
                with self.assertRaises(carrier_app.BuildError):
                    carrier_app.load_recovery_bundle(state)
                self.assertTrue(journal.is_file())
                self.assertEqual((victim / "keep.txt").read_text(encoding="utf-8"), "keep")
                self.assertEqual((root / "bundle" / "carrier.plist").read_bytes(), b"active")


class ResetRevalidationTests(unittest.TestCase):
    def test_profile_change_between_plan_and_send_blocks_reset(self):
        phone = FakePhone(sims=[Sim("kOne", IMSI, ICCID, "250", "01",
                                    "com.apple.MTS_ru", "73.0")])
        with tempfile.TemporaryDirectory() as temp, phone.attached(), \
                mock.patch("carrier_app.state_root", return_value=Path(temp)), \
                mock.patch("carrier_app.program_root", return_value=Path(temp)), \
                mock.patch.object(carrier_app, "_cdn_integration", return_value=None):
            overview = asyncio.run(carrier_app.read_states())
            items = carrier_app.build_reset_items(carrier_app.load_catalog(), [overview["lines"][0]])
            phone.sims[0].version = "74.0"
            send = mock.AsyncMock()
            with mock.patch.object(carrier_app, "send_once", send):
                self.assertEqual(asyncio.run(carrier_app.execute_reset(items)), 2)
            send.assert_not_awaited()
            self.assertEqual(phone.resets, 0)

    def test_rollback_does_not_reinstall_on_another_phone_after_reset(self):
        with VirtualIPhoneBench() as bench:
            self.assertEqual(bench.install_first_profile(), 0)
            core = bench.engine.core
            source = Path("embedded_catalog/vodafone-d83/Vodafone_ro.bundle")
            state = bench.engine.read()["lines"][0]
            core.save_recovery_bundle(state, source, "com.apple.Vodafone_ro", "73.0")
            bench.phone.sims[0].version = "74.0"
            bench.refresh_view()
            with bench.engine.callbacks(lambda text: None, lambda prompt, transcript: False):
                plan = bench.engine.rollback_binding_plan()
            self.assertEqual(plan["blockers"], [])

            async def reset_then_swap(items):
                bench.phone.product = "iPhone17,2"
                bench.phone.hardware = "D94AP"
                return 0

            sent_before = list(bench.phone.sent_selectors)
            with mock.patch.object(core, "execute_reset", side_effect=reset_then_swap):
                with self.assertRaisesRegex(core.BuildError, "устройство или прошивка изменились"):
                    bench.engine.rollback_binding_apply(plan)
            self.assertEqual(bench.phone.sent_selectors, sent_before)


class PackageDigestTests(unittest.TestCase):
    def _prepared_digest(self, package_dir):
        import hashlib as _hashlib
        from tools.install_prepared_pair import inspect_package_bundle
        manifest = carrier_app.load_manifest(package_dir)
        _payload, files = inspect_package_bundle(package_dir, "forward", manifest)
        digest = _hashlib.sha256()
        for name in sorted(files):
            digest.update(name.encode("utf-8"))
            digest.update(b"\0")
            digest.update(files[name])
        return digest.hexdigest()

    def _telia_profile(self):
        donor = (Path(__file__).resolve().parent / "embedded_catalog" /
                 "telia62-d83" / "Telia_dk.bundle")
        return {"key": "telia62", "path": "telia62-d83/Telia_dk.bundle",
                "identifier": "com.apple.Telia_dk", "version": "62.0",
                "label": "Telia_dk 62.0", "channel": "stable",
                "package_digest": bundle_digest(donor)}

    def test_changed_source_bytes_block_rollback_preparation(self):
        donor = Path(__file__).resolve().parent / "embedded_catalog" / "vodafone-d83" / "Vodafone_ro.bundle"
        entry = {"key": "vd", "path": donor.as_posix(),
                 "identifier": "com.apple.Vodafone_ro", "version": "73.0",
                 "package_digest": "0" * 64}
        with self.assertRaisesRegex(carrier_app.BuildError, "пакет восстановления изменился"):
            carrier_app.prepare_package(entry, line())

    def test_cached_recovery_ipcc_must_match_the_approved_bundle_not_a_sidecar(self):
        import argparse
        from tools.build_selector_ipcc import build_selection
        state = line()
        profile = self._telia_profile()
        expected = profile["package_digest"]
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch.object(carrier_app, "state_root", return_value=Path(temp)):
            prepared = carrier_app.prepare_package(profile, state)
            self.assertEqual(self._prepared_digest(prepared), expected)
            shutil.rmtree(prepared)
            other = (Path(__file__).resolve().parent / "embedded_catalog" /
                     "telia62-d73" / "Telia_dk.bundle")
            args = argparse.Namespace(
                donor=other, donor_identifier="com.apple.Telia_dk", donor_slug="telia62",
                legacy_donor=False, donor_channel="stable", catalog_build="",
                static_only=False, state=state, state_json=None, output=prepared)
            self.assertEqual(build_selection(args), 0)
            self.assertNotEqual(self._prepared_digest(prepared), expected)
            # A stale/forged sidecar alone must not certify the wrong IPCC.
            (prepared.parent / (prepared.name + ".digest")).write_text(
                expected + "\n", encoding="utf-8")
            rebuilt = carrier_app.prepare_package(profile, state)
            self.assertEqual(rebuilt, prepared)
            self.assertEqual(self._prepared_digest(rebuilt), expected)

    def test_restore_checks_unresolved_before_already_active_shortcut(self):
        state = line(bundle_identifier="com.apple.MTS_ru", bundle_version="73.0")
        original = {"bundle_identifier": "com.apple.MTS_ru", "bundle_version": "73.0"}
        profile = {"key": "mts", "path": "mts-d83/MTS_ru.bundle",
                   "identifier": "com.apple.MTS_ru", "version": "73.0",
                   "label": "MTS_ru 73.0"}
        cached = ({"path": "", "identifier": "com.apple.MTS_ru", "version": "73.0",
                   "label": "MTS_ru 73.0"}, Path("/tmp/cached-pkg"))
        for cached_value in (None, cached):
            with self.subTest(cached=bool(cached_value)), \
                    tempfile.TemporaryDirectory() as temp, \
                    mock.patch.object(carrier_app, "state_root", return_value=Path(temp)), \
                    mock.patch.object(carrier_app, "remember_baseline", return_value=original), \
                    mock.patch.object(carrier_app, "exact_profile", return_value=profile), \
                    mock.patch.object(carrier_app, "cached_rollback_package",
                                      return_value=cached_value), \
                    mock.patch("builtins.print"):
                carrier_app.save_binding(state, carrier_app.BINDING_PENDING,
                                         identity=original, reason="test")
                with self.assertRaisesRegex(carrier_app.BuildError, "результат неизвестен"):
                    carrier_app.build_restore_plan(
                        [profile], [state], allow_legacy_prompt=False)

    def test_stale_cached_rollback_is_replaced_with_current_firmware_package(self):
        import io
        profile = self._telia_profile()
        original = {"bundle_identifier": "com.apple.Telia_dk", "bundle_version": "62.0"}
        old_state = line(version="27.2", build="24B119")
        new_state = line(version="27.2.1", build="24B156")
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch.object(carrier_app, "state_root", return_value=Path(temp)), \
                mock.patch.object(carrier_app, "remember_baseline", return_value=original), \
                mock.patch.object(carrier_app, "refuse_unresolved_attempt"), \
                mock.patch.object(carrier_app, "already_active", return_value=False), \
                mock.patch("builtins.print"):
            carrier_app.make_private_dir(carrier_app.baseline_path(old_state).parent)
            carrier_app.write_receipt(carrier_app.baseline_path(old_state), {
                "format": 1, "selector_sha256": carrier_app.selector_digest(old_state),
                "original": original, "identifiers_recorded": False})
            old_package = carrier_app.prepare_package(profile, old_state)
            carrier_app.save_rollback_package(old_state, original, profile, old_package)
            self.assertIsNotNone(carrier_app.cached_rollback_package(old_state, original))
            self.assertIsNone(carrier_app.cached_rollback_package(new_state, original))
            plan, _notes = carrier_app.build_restore_plan(
                [profile], [new_state], allow_legacy_prompt=False)
            self.assertEqual(len(plan), 1)
            manifest = carrier_app.load_manifest(plan[0][2])
            self.assertEqual(manifest["target"]["version"], "27.2.1")
            self.assertEqual(manifest["target"]["build"], "24B156")
            carrier_app._require_manifest_target(manifest, new_state, required=True)

    def test_cached_expert_restore_warns_about_incompatible_ipcc_board(self):
        state = line()
        original = {"bundle_identifier": "com.apple.Telia_dk", "bundle_version": "62.0"}
        d73 = (Path(__file__).resolve().parent / "embedded_catalog" /
               "telia62-d73" / "Telia_dk.bundle")
        profile = {"key": "telia62-d73", "path": "telia62-d73/Telia_dk.bundle",
                   "identifier": "com.apple.Telia_dk", "version": "62.0",
                   "label": "Telia_dk 62.0"}
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch.object(carrier_app, "state_root", return_value=Path(temp)), \
                mock.patch.object(carrier_app, "remember_baseline", return_value=original), \
                mock.patch.object(carrier_app, "refuse_unresolved_attempt"), \
                mock.patch("builtins.print") as printed:
            carrier_app.make_private_dir(carrier_app.baseline_path(state).parent)
            carrier_app.write_receipt(carrier_app.baseline_path(state), {
                "format": 1, "selector_sha256": carrier_app.selector_digest(state),
                "original": original, "identifiers_recorded": False})
            package = carrier_app.prepare_package(profile, state)
            carrier_app.save_rollback_package(state, original, profile, package)
            plan, _notes = carrier_app.build_restore_plan(
                [], [state], allow_legacy_prompt=False, expert=True)
            self.assertEqual(len(plan), 1)
            text = " ".join(str(a) for call in printed.call_args_list for a in call.args)
            self.assertIn("ВНИМАНИЕ", text)
            self.assertIn("не содержит настроек для платы", text)

    def test_cached_prepared_package_rebuilds_after_ios_update(self):
        profile = self._telia_profile()
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch.object(carrier_app, "state_root", return_value=Path(temp)):
            old_state = line(version="27.1", build="24B100")
            new_state = line(version="27.2", build="24B119")
            first = carrier_app.prepare_package(profile, old_state)
            first_manifest = carrier_app.load_manifest(first)
            self.assertEqual(first_manifest["target"]["version"], "27.1")
            second = carrier_app.prepare_package(profile, new_state)
            self.assertEqual(second, first)
            manifest = carrier_app.load_manifest(second)
            self.assertEqual(manifest["target"]["version"], "27.2")
            self.assertEqual(manifest["target"]["build"], "24B119")
            carrier_app._require_manifest_target(manifest, new_state, required=True)


class UsbReconnectTests(unittest.TestCase):
    def test_transient_absence_is_waited_for(self):
        phone = FakePhone(sims=[Sim("kOne", IMSI, ICCID, "250", "01",
                                    "com.apple.MTS_ru", "73.0")])
        original = phone.list_devices
        calls = {"n": 0}

        async def flaky(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                phone.absent_now = 2
            return await original(*args, **kwargs)

        phone.list_devices = flaky
        with phone.attached(), mock.patch.object(carrier_app, "RECONNECT_TIMEOUT", 2.0), \
                mock.patch.object(carrier_app, "POLL_INTERVAL", 0.01):
            overview = asyncio.run(carrier_app._read_states_waiting(5))
        self.assertEqual(overview["udid"], phone.udid)
        self.assertGreaterEqual(calls["n"], 3)


class GuiLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.core = FakeCore()
        self.addCleanup(self.core.tmp.cleanup)
        self.root = tk.Tk()
        def cleanup_root():
            try:
                if self.root.winfo_exists():
                    self.root.destroy()
            except tk.TclError:
                pass
        self.addCleanup(cleanup_root)
        self.app = gui_app.Window(self.root, gui_app.Engine(self.core), autoload=False)


    def test_destroy_releases_the_window_graph(self):
        import weakref
        refs=[]
        for _ in range(6):
            root=tk.Tk()
            app=gui_app.Window(root,gui_app.Engine(self.core),autoload=False)
            refs.append(weakref.ref(app))
            root.update_idletasks(); root.destroy()
            del app,root
        gc.collect(); gc.collect()
        self.assertEqual([r() for r in refs if r() is not None], [])


    def test_destroy_during_worker_finishes_without_cleared_attributes(self):
        started = threading.Event(); release = threading.Event()
        def work():
            started.set(); release.wait(2); return 0
        self.app.start('Проверка', work, lambda *args: None, mode='read')
        self.assertTrue(started.wait(2))
        class ReleaseOnFinalize:
            def __del__(self):
                release.set()
        self.app._test_release = ReleaseOnFinalize()
        self.root.destroy()
        deadline = time.monotonic() + 3
        worker = next((t for t in threading.enumerate() if t.name == 'carrier-worker'), None)
        while worker is not None and worker.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(worker is None or not worker.is_alive(), 'worker did not finish after destroy')
        events = []
        while True:
            try: events.append(self.app.events.get_nowait())
            except Exception: break
        done = [payload for kind, payload in events if kind == 'done']
        self.assertEqual(len(done), 1)
        self.assertIsNone(done[0][3])
        self.assertEqual(done[0][2], 0)

    def test_destroy_releases_a_queued_confirmation(self):
        def work():
            return self.app.ask("Подтвердите", "Проверка")
        self.app.start("Привязка пакетов", work, mode="write")
        deadline = time.monotonic() + 3
        while self.app.events.qsize() == 0 and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)
        self.assertGreater(self.app.events.qsize(), 0)
        self.root.destroy()
        deadline = time.monotonic() + 3
        worker = next((t for t in threading.enumerate() if t.name == "carrier-worker"), None)
        while worker is not None and worker.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(worker is None or not worker.is_alive(), "worker remained blocked after destroy")

    def test_failed_confirmation_construction_restores_the_page(self):
        page = self.app.current_page
        with mock.patch.object(self.app, "_confirmation_shell", side_effect=RuntimeError("render")):
            with self.assertRaises(RuntimeError):
                self.app.confirm_inline("Привязать пакеты", "Проверка", "План", lambda value: None)
        self.assertIsNone(self.app.pending_confirm)
        self.assertIsNone(getattr(self.app, "confirm_frame", None))
        self.assertTrue(self.app.pages[page].winfo_manager(), "page was left hidden")


class BuildGateTests(unittest.TestCase):
    def test_stamp_bundle_version(self):
        with tempfile.TemporaryDirectory() as temp:
            bundle = Path(temp) / "CarrierSelector.app"
            (bundle / "Contents").mkdir(parents=True)
            (bundle / "Contents" / "Info.plist").write_bytes(
                b'<?xml version="1.0" encoding="UTF-8"?>'
                b'<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
                b'"http://www.apple.com/DTDs/PropertyList-1.0.dtd">'
                b'<plist version="1.0"><dict>'
                b'<key>CFBundleShortVersionString</key><string>0.0.0</string>'
                b'</dict></plist>')
            build_native.stamp_bundle_version(bundle)
            self.assertIn(b"<string>7.0.2</string>", (bundle / "Contents" / "Info.plist").read_bytes())

    def test_minos_parser(self):
        self.assertEqual(build_native.minos_tuple("minos 27.2 sdk 27.2"), (27, 2, 0))
        self.assertEqual(build_native.minos_tuple("minos 11.0"), (11, 0, 0))
        self.assertIsNone(build_native.minos_tuple("no build version"))

    def test_final_provenance_and_manifest_match_the_frozen_files(self):
        from release_info import PROVENANCE_NAME
        root = Path(__file__).resolve().parent
        provenance = json.loads((root / PROVENANCE_NAME).read_text())
        parent = root / provenance["parent_manifest"]
        parent_provenance = root / provenance["parent_provenance"]
        # The provenance links the 7.0.2 tree to the released 7.0.1 snapshot.
        self.assertEqual(provenance["release"], "7.0.2")
        self.assertEqual(provenance["parent_manifest"], "CarrierSelector-7.0.1-SHA256.txt")
        self.assertEqual(provenance["parent_provenance"], "CarrierSelector-7.0.1-PROVENANCE.json")
        self.assertEqual(hashlib.sha256(parent.read_bytes()).hexdigest(),
                         provenance["parent_manifest_sha256"])
        self.assertEqual(hashlib.sha256(parent_provenance.read_bytes()).hexdigest(),
                         provenance["parent_provenance_sha256"])
        # These digests identify the actual published release/7.0.1 snapshot
        # (branch release/7.0.1, commit 680f00ca60742c2f15f1f0c8ff52048e61ba542a).
        self.assertEqual(provenance["parent_manifest_sha256"],
                         "89145f7ed08e845c7a59c756e2e680a245e47bd58afb7ea9bea01636a0a09e5b")
        self.assertEqual(provenance["parent_provenance_sha256"],
                         "b744b8c1b847ed391c76b30bb0fd20305ce89ff8b4928e7af2164464322db045")
        changed = provenance["changed_files"]
        self.assertIn("release_info.py", changed)
        self.assertIn("test_release_info.py", changed)
        for path, row in changed.items():
            if path == PROVENANCE_NAME:
                # A file cannot record its own current digest; the manifest
                # (regenerated after this file) binds it instead.
                self.assertIsNone(row.get("release_sha256"))
                continue
            target = root / path
            self.assertTrue(target.is_file(), path)
            self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(),
                             row["release_sha256"], path)
        build_native.verify_candidate_sources()



class RecoveryCrashTests(unittest.TestCase):
    def _setup(self, root):
        state = line()
        active = root / "active-source"; pending = root / "pending-source"
        active.mkdir(); pending.mkdir()
        (active / "carrier.plist").write_bytes(b"active")
        (pending / "carrier.plist").write_bytes(b"pending")
        with mock.patch("carrier_app.state_root", return_value=root):
            carrier_app.save_recovery_bundle(state, active, "com.apple.MTS_ru", "73.0")
            carrier_app.save_recovery_bundle(state, pending, "com.apple.MTS_ru", "74.0", pending=True)
        return carrier_app.recovery_dir(state)

    def test_interrupted_commit_restores_active_and_pending(self):
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch("carrier_app.state_root", return_value=Path(temp)):
            root = self._setup(Path(temp))
            archive = root / "archive" / "73.0"
            archive.parent.mkdir(parents=True)
            (root / "bundle").rename(archive)
            carrier_app._write_recovery_journal(root, "pending-moved", archive)
            (root / "pending").rename(root / "bundle")
            # Metadata still describes the old active generation.
            carrier_app.load_recovery_bundle(line())
            self.assertEqual((root / "bundle" / "carrier.plist").read_bytes(), b"active")
            self.assertEqual((root / "pending" / "carrier.plist").read_bytes(), b"pending")
            self.assertFalse((root / "commit-journal.json").exists())

    def test_completed_metadata_is_not_rolled_back(self):
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch("carrier_app.state_root", return_value=Path(temp)):
            root = self._setup(Path(temp))
            carrier_app.commit_recovery_bundle(line())
            archive = root / "archive" / "73.0"
            carrier_app._write_recovery_journal(root, "metadata-pending", archive)
            carrier_app.load_recovery_bundle(line())
            self.assertEqual((root / "bundle" / "carrier.plist").read_bytes(), b"pending")
            self.assertFalse((root / "commit-journal.json").exists())


    def test_archiving_crash_keeps_the_pending_generation(self):
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch("carrier_app.state_root", return_value=Path(temp)):
            root = self._setup(Path(temp))
            carrier_app._write_recovery_journal(root, "archiving", root / "archive" / "73.0")
            carrier_app.load_recovery_bundle(line())
            self.assertEqual((root / "bundle" / "carrier.plist").read_bytes(), b"active")
            self.assertTrue((root / "pending" / "carrier.plist").is_file())
            self.assertTrue((root / "pending-metadata.json").is_file())
            self.assertFalse((root / "commit-journal.json").exists())

    def test_metadata_written_with_failed_journal_update_still_commits(self):
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch("carrier_app.state_root", return_value=Path(temp)):
            root = self._setup(Path(temp))
            real = carrier_app._write_recovery_journal
            def journal(path, state, archive):
                if state == "metadata-written":
                    raise OSError("journal write")
                return real(path, state, archive)
            with mock.patch("carrier_app._write_recovery_journal", side_effect=journal):
                carrier_app.commit_recovery_bundle(line())
            self.assertEqual((root / "bundle" / "carrier.plist").read_bytes(), b"pending")
            self.assertFalse((root / "pending").exists())
            self.assertFalse((root / "pending-metadata.json").exists())
            self.assertFalse((root / "commit-journal.json").exists())

    def test_discard_repairs_an_interrupted_commit_before_deleting(self):
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch("carrier_app.state_root", return_value=Path(temp)):
            root = self._setup(Path(temp))
            archive = root / "archive" / "73.0"; archive.parent.mkdir(parents=True)
            (root / "bundle").rename(archive)
            carrier_app._write_recovery_journal(root, "pending-moved", archive)
            (root / "pending").rename(root / "bundle")
            carrier_app.discard_recovery_pending(line())
            self.assertEqual((root / "bundle" / "carrier.plist").read_bytes(), b"active")
            self.assertFalse((root / "pending").exists())
            self.assertFalse((root / "commit-journal.json").exists())

    def test_unreadable_journal_is_preserved_for_retry(self):
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch("carrier_app.state_root", return_value=Path(temp)):
            root = self._setup(Path(temp))
            journal = root / "commit-journal.json"
            carrier_app._write_recovery_journal(root, "pending-moved", None)
            journal.chmod(0)
            try:
                with self.assertRaises(OSError):
                    carrier_app.load_recovery_bundle(line())
                self.assertTrue(journal.exists())
            finally:
                journal.chmod(0o600)

    def test_failed_repair_keeps_the_journal(self):
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch("carrier_app.state_root", return_value=Path(temp)):
            root = self._setup(Path(temp))
            archive = root / "archive" / "73.0"; archive.parent.mkdir(parents=True)
            (root / "bundle").rename(archive)
            carrier_app._write_recovery_journal(root, "pending-moved", archive)
            (root / "pending").rename(root / "bundle")
            with mock.patch.object(Path, "rename", side_effect=OSError("locked")):
                with self.assertRaises(OSError):
                    carrier_app.load_recovery_bundle(line())
            self.assertTrue((root / "commit-journal.json").exists())


    @unittest.skipIf(sys.platform == "win32", "POSIX permissions are not enforced here")
    def test_unreadable_metadata_keeps_journal_and_bundles(self):
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch("carrier_app.state_root", return_value=Path(temp)):
            root = self._setup(Path(temp))
            archive = root / "archive" / "73.0"; archive.parent.mkdir(parents=True)
            (root / "bundle").rename(archive)
            carrier_app._write_recovery_journal(root, "metadata-pending", archive)
            (root / "pending").rename(root / "bundle")
            metadata = root / "metadata.json"
            metadata.chmod(0)
            try:
                with self.assertRaises(OSError):
                    carrier_app.load_recovery_bundle(line())
                self.assertTrue((root / "commit-journal.json").exists())
                self.assertTrue((root / "bundle" / "carrier.plist").is_file())
            finally:
                metadata.chmod(0o600)


    def test_first_commit_without_metadata_is_repaired_not_blocked(self):
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch("carrier_app.state_root", return_value=Path(temp)):
            state = line()
            root = carrier_app.recovery_dir(state)
            pending = Path(temp) / "pending-source"; pending.mkdir()
            (pending / "carrier.plist").write_bytes(b"first")
            carrier_app.save_recovery_bundle(state, pending, "com.apple.MTS_ru", "73.0", pending=True)
            archive = None
            carrier_app._write_recovery_journal(root, "metadata-pending", archive)
            (root / "pending").rename(root / "bundle")
            self.assertFalse((root / "metadata.json").exists())
            self.assertIsNone(carrier_app.load_recovery_bundle(state))
            self.assertEqual((root / "pending" / "carrier.plist").read_bytes(), b"first")
            self.assertFalse((root / "commit-journal.json").exists())

class RecoveryStateTests(unittest.TestCase):
    """Damage must be distinguishable from absence, with a concrete reason."""

    SOURCE = Path(__file__).resolve().parent / 'tests' / 'fixtures' / 'update_pair' / 'old.bundle'

    def _save(self, root, state, *, pending=False):
        with mock.patch.object(carrier_app, 'state_root', return_value=root):
            carrier_app.save_recovery_bundle(state, self.SOURCE, 'com.apple.1and1_de', '72.0',
                                             pending=pending)

    def _state(self, root, state, *, pending=False):
        with mock.patch.object(carrier_app, 'state_root', return_value=root):
            return (carrier_app.pending_recovery_bundle_state(state) if pending
                    else carrier_app.recovery_bundle_state(state))

    def _dir(self, root, state):
        return root / 'recovery' / carrier_app.selector_digest(state)

    def test_active_recovery_absent_valid_and_damaged(self):
        state = line()
        with tempfile.TemporaryDirectory() as temp:
            self.assertEqual(self._state(Path(temp), state)[0], 'absent')
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); self._save(root, state)
            status, record, reason = self._state(root, state)
            self.assertEqual((status, record['version'], reason), ('valid', '72.0', ''))
        for prepare, fragment in (
                (lambda d: (d / 'metadata.json').write_text('{bad'), 'повреждены'),
                (lambda d: (d / 'metadata.json').unlink(), 'нет файла метаданных'),
                (lambda d: shutil.rmtree(d / 'bundle'), 'отсутствует'),
                (lambda d: (d / 'bundle' / 'carrier.plist').write_bytes(b'changed'),
                 'контрольная сумма'),
                (lambda d: (d / 'metadata.json').write_text(json.dumps(
                    dict(json.loads((d / 'metadata.json').read_text()), selector_sha256='0' * 64))),
                 'другой SIM')):
            with tempfile.TemporaryDirectory() as temp:
                root = Path(temp); self._save(root, state)
                prepare(self._dir(root, state))
                status, record, reason = self._state(root, state)
                self.assertEqual(status, 'damaged')
                self.assertIn(fragment, reason)
                self.assertIsNone(record)

    def test_unreadable_bytes_missing_digest_and_dangling_link_are_damaged(self):
        state = line()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); self._save(root, state)
            (self._dir(root, state) / 'metadata.json').write_bytes(b'\xff\xfe\x00')
            status, _, reason = self._state(root, state)
            self.assertEqual(status, 'damaged'); self.assertIn('не читаются', reason)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); self._save(root, state)
            meta = self._dir(root, state) / 'metadata.json'
            data = json.loads(meta.read_text()); data.pop('digest')
            meta.write_text(json.dumps(data))
            status, _, reason = self._state(root, state)
            self.assertEqual(status, 'damaged'); self.assertIn('контрольной суммы', reason)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); folder = self._dir(root, state)
            folder.mkdir(parents=True)
            (folder / 'pending').symlink_to(folder / 'missing-target')
            status, _, reason = self._state(root, state, pending=True)
            self.assertEqual(status, 'damaged'); self.assertIn('ссылкой', reason)

    def test_recovery_owner_distinguishes_legacy_valid_and_damaged(self):
        self.assertEqual(carrier_app.recovery_owner({})[0], 'legacy')
        self.assertEqual(carrier_app.recovery_owner({'device': None})[0], 'legacy')
        state, owner, _ = carrier_app.recovery_owner(
            {'device': {'udid': 'u', 'product': 'p', 'hardware': 'h'}})
        self.assertEqual((state, owner['udid']), ('valid', 'u'))
        state, _, reason = carrier_app.recovery_owner({'device': 'broken'})
        self.assertEqual(state, 'damaged'); self.assertIn('неверный формат', reason)
        state, _, reason = carrier_app.recovery_owner({'device': {'udid': 'u'}})
        self.assertEqual(state, 'damaged')
        self.assertIn('product', reason); self.assertIn('hardware', reason)

    def test_damaged_device_metadata_is_blocked_but_legacy_is_valid(self):
        state = line()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with mock.patch.object(carrier_app, 'state_root', return_value=root):
                carrier_app.save_recovery_bundle(
                    state, self.SOURCE, 'com.apple.1and1_de', '72.0',
                    metadata={'device': {'product': state['product']}})
            status, record, reason = self._state(root, state)
            self.assertEqual(status, 'damaged')
            self.assertIn('device', reason); self.assertIsNone(record)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); self._save(root, state)  # no device field: legacy
            status, record, _ = self._state(root, state)
            self.assertEqual((status, record['version']), ('valid', '72.0'))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with mock.patch.object(carrier_app, 'state_root', return_value=root):
                carrier_app.save_recovery_bundle(
                    state, self.SOURCE, 'com.apple.1and1_de', '72.0', pending=True,
                    metadata={'device': {'product': state['product']}})
            status, record, reason = self._state(root, state, pending=True)
            self.assertEqual(status, 'damaged')
            self.assertIn('device', reason); self.assertIsNone(record)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); self._save(root, state, pending=True)  # legacy pending
            status, record, _ = self._state(root, state, pending=True)
            self.assertEqual((status, record['version']), ('valid', '72.0'))

    def test_pending_recovery_states_and_loader(self):
        state = line()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(self._state(root, state, pending=True)[0], 'absent')
            self._save(root, state, pending=True)
            status, record, _ = self._state(root, state, pending=True)
            self.assertEqual(status, 'valid')
            (self._dir(root, state) / 'pending-metadata.json').write_text('{bad')
            self.assertEqual(self._state(root, state, pending=True)[0], 'damaged')
            with mock.patch.object(carrier_app, 'state_root', return_value=root):
                self.assertIsNone(carrier_app.load_pending_recovery_bundle(state))
                self.assertIsNone(carrier_app.load_recovery_bundle(state))

class ConfirmationOverlayTests(unittest.TestCase):
    def test_failure_after_overlay_creation_removes_the_full_layer(self):
        core = FakeCore(); self.addCleanup(core.tmp.cleanup)
        root = tk.Tk()
        self.addCleanup(lambda: root.winfo_exists() and root.destroy())
        app = gui_app.Window(root, gui_app.Engine(core), autoload=False)
        app.set_view(app.engine.refresh()); root.update()
        with mock.patch.object(gui_app, "RoundedPanel", side_effect=RuntimeError("card")):
            with self.assertRaises(RuntimeError):
                app.confirm_inline("Привязать пакеты", "Проверка", "План", lambda value: None)
        self.assertIsNone(app.confirm_overlay)
        leftovers = [w for w in app.host.winfo_children()
                     if w.winfo_manager() == "place" and str(w.place_info().get("relwidth")) == "1"]
        self.assertEqual(leftovers, [], "full-window overlay remained")



    def test_late_confirmation_failure_clears_escape_binding(self):
        core = FakeCore(); self.addCleanup(core.tmp.cleanup)
        root = tk.Tk()
        def cleanup():
            try:
                if root.winfo_exists(): root.destroy()
            except tk.TclError: pass
        self.addCleanup(cleanup)
        app = gui_app.Window(root, gui_app.Engine(core), autoload=False)
        with mock.patch.object(app, "update_controls", side_effect=RuntimeError("render")):
            with self.assertRaises(RuntimeError):
                app.confirm_inline("Привязать пакеты", "Проверка", "План", lambda value: None)
        self.assertIsNone(app._confirm_escape_id)
        self.assertIsNone(app.pending_confirm)

class SlotSwapTests(unittest.TestCase):
    def test_rollback_follows_the_sim_after_reset_swaps_slots(self):
        donor = Path(__file__).resolve().parent / "embedded_catalog" / "vodafone-d83" / "Vodafone_ro.bundle"
        with VirtualIPhoneBench(dual_sim=True) as bench:
            self.assertEqual(bench.install_first_profile(), 0)
            core = bench.engine.core
            state = bench.engine.read()["lines"][0]
            core.save_recovery_bundle(state, donor, "com.apple.Vodafone_ro", "73.0")
            bench.phone.sims[0].version = "74.0"
            bench.refresh_view()
            with bench.engine.callbacks(lambda text: None, lambda prompt, transcript: False):
                plan = bench.engine.rollback_binding_plan()
            self.assertEqual(plan["blockers"], [])

            async def swap(items):
                first, second = bench.phone.sims[0], bench.phone.sims[1]
                first.slot, second.slot = "kTwo", "kOne"
                first.user_active = False
                first.bundle, first.version = first.system
                return 0

            original_slot = bench.phone.sims[0].slot
            with mock.patch.object(core, "execute_reset", side_effect=swap):
                code = bench.engine.rollback_binding_apply(plan)
            self.assertEqual(code, 0)
            moved = next(sim for sim in bench.phone.sims if sim.slot != original_slot)
            self.assertEqual(moved.version, "73.0")
            self.assertFalse(bench.phone.orphans)




class ResetDurabilityTests(unittest.IsolatedAsyncioTestCase):
    """A RESET whose outcome is unknown is a durable unfinished operation."""

    async def _run(self, send_error, previous=None, existing=None, verify=None):
        state = line()
        seen = []

        async def fake_watch(_serial, _selector, started, _answered, _evidence):
            started.set()
            await asyncio.Event().wait()   # cancelled by execute_reset

        async def fake_send(_payload, expected_serial=None):
            seen.append(carrier_app.load_binding(state))
            raise send_error

        overview = {key: state[key] for key in
                    ("udid", "product", "hardware", "version", "build")}
        overview["lines"] = [state]
        item = {
            "state": state,
            "selector": carrier_app.normalized_selector(IMSI, ICCID),
            "digest": carrier_app.selector_digest(state),
            "payload": b"reset",
            "expected_live": {"bundle_identifier": state["bundle_identifier"],
                              "bundle_version": state["bundle_version"]},
            "expected": None, "expected_label": "общий профиль iOS",
        }
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch.object(carrier_app, "state_root", return_value=Path(temp)), \
                mock.patch.object(carrier_app, "read_states", mock.AsyncMock(return_value=overview)), \
                mock.patch.object(carrier_app, "_read_states_waiting", mock.AsyncMock(return_value=overview)), \
                mock.patch.object(carrier_app, "watch_reset_answer", fake_watch), \
                mock.patch.object(carrier_app, "send_once", fake_send), \
                mock.patch.object(carrier_app, "restart_once", mock.AsyncMock()), \
                mock.patch.object(carrier_app, "wait_for_reboot", mock.AsyncMock(return_value=True)), \
                mock.patch.object(carrier_app, "wait_for_reset", mock.AsyncMock(return_value=(set(), {}))), \
                mock.patch.object(carrier_app, "RESET_LOG_WAIT", 0):
            if previous is not None:
                carrier_app.save_binding(state, carrier_app.BINDING_BOUND,
                                         identity=previous, live_before=previous,
                                         reason="install-verified")
            if existing is not None:
                carrier_app.save_binding(state, existing["status"],
                                         identity=existing.get("identity"),
                                         live_before=existing.get("live_before"),
                                         device=state, reason=existing.get("reason", ""))
            code = await carrier_app.execute_reset([item])
            binding = carrier_app.load_binding(state)
            if verify is not None:
                verify(state, binding)
            return code, seen, binding

    async def test_uncertain_reset_keeps_a_durable_unresolved_record(self):
        code, seen, binding = await self._run(carrier_app.ConnectionTerminatedError("lost"))
        self.assertEqual(code, 3)
        self.assertEqual(seen[0]["status"], carrier_app.BINDING_PENDING)
        self.assertEqual(binding["status"], carrier_app.BINDING_PENDING)
        self.assertTrue(str(binding.get("reason", "")).startswith("reset"))
        self.assertEqual(binding.get("device_proof"), carrier_app.device_proof(line()))

    async def test_uncertain_reset_preserves_higher_protected_threshold(self):
        higher = {"bundle_identifier": "com.apple.MTS_ru", "bundle_version": "75.0"}
        code, _seen, binding = await self._run(
            carrier_app.ConnectionTerminatedError("lost"), previous=higher)
        self.assertEqual(code, 3)
        self.assertEqual((binding.get("live_before") or {}).get("bundle_version"), "75.0")

    async def test_rejected_repeat_reset_preserves_unfinished_reset_gate(self):
        existing = {
            "status": carrier_app.BINDING_PENDING,
            "identity": {"bundle_identifier": "com.apple.MTS_ru", "bundle_version": "73.0"},
            "live_before": {"bundle_identifier": "com.apple.MTS_ru", "bundle_version": "75.0"},
            "reason": "reset-started",
        }
        def check(state, binding):
            self.assertFalse(carrier_app.unresolved_install_retryable(state))
            with self.assertRaises(carrier_app.BuildError):
                carrier_app.refuse_unresolved_attempt(state, "Telia_dk 68.0", allow=True)
        code, _seen, binding = await self._run(
            carrier_app.InstallRejectedError("refused"), existing=existing, verify=check)
        self.assertEqual(code, 2)
        self.assertEqual(binding["status"], carrier_app.BINDING_PENDING)
        self.assertEqual(binding["reason"], "reset-started")

    async def test_second_sim_record_failure_still_reboots_sent_first_sim(self):
        first = line()
        second = line(slot="kTwo", imsi="250020000000002", iccid="8970100000000000022",
                      bundle_identifier="com.apple.VimpelCom_ru", bundle_version="74.0")
        overview = {key: first[key] for key in
                    ("udid", "product", "hardware", "version", "build")}
        overview["lines"] = [first, second]
        items = []
        for state in (first, second):
            items.append({
                "state": state,
                "selector": carrier_app.normalized_selector(state["imsi"], state["iccid"]),
                "digest": carrier_app.selector_digest(state),
                "payload": b"reset",
                "expected_live": {"bundle_identifier": state["bundle_identifier"],
                                  "bundle_version": state["bundle_version"]},
                "expected": None, "expected_label": "общий профиль iOS",
            })

        async def fake_watch(_serial, _selector, started, _answered, _evidence):
            started.set()
            await asyncio.Event().wait()

        send = mock.AsyncMock(return_value=None)
        restart = mock.AsyncMock(return_value=None)
        original_save = carrier_app.save_binding

        def flaky(save_state, status, **kwargs):
            result = original_save(save_state, status, **kwargs)
            if save_state.get("imsi") == second["imsi"]:
                raise carrier_app.BuildError("record readback failed")
            return result

        with tempfile.TemporaryDirectory() as temp, \
                mock.patch.object(carrier_app, "state_root", return_value=Path(temp)), \
                mock.patch.object(carrier_app, "read_states", mock.AsyncMock(return_value=overview)), \
                mock.patch.object(carrier_app, "_read_states_waiting", mock.AsyncMock(return_value=overview)), \
                mock.patch.object(carrier_app, "watch_reset_answer", fake_watch), \
                mock.patch.object(carrier_app, "send_once", send), \
                mock.patch.object(carrier_app, "restart_once", restart), \
                mock.patch.object(carrier_app, "wait_for_reboot", mock.AsyncMock(return_value=True)), \
                mock.patch.object(carrier_app, "wait_for_reset", mock.AsyncMock(return_value=(set(), {}))), \
                mock.patch.object(carrier_app, "wait_for_selected_lines_by_digest", mock.AsyncMock(return_value=True)), \
                mock.patch.object(carrier_app, "RESET_LOG_WAIT", 0), \
                mock.patch.object(carrier_app, "RESET_LOG_SETTLE", 0), \
                mock.patch.object(carrier_app, "save_binding", side_effect=flaky):
            code = await carrier_app.execute_reset(items)
            self.assertIsNone(carrier_app.load_binding(second))
            first_binding = carrier_app.load_binding(first)
        self.assertEqual(send.await_count, 1)
        self.assertEqual(restart.await_count, 1)
        self.assertEqual(code, 3)
        self.assertEqual(first_binding["status"], carrier_app.BINDING_PENDING)

    async def test_failed_readback_before_send_restores_the_confirmed_record(self):
        state = line()

        async def fake_watch(_serial, _selector, started, _answered, _evidence):
            started.set()
            await asyncio.Event().wait()

        async def no_send(_payload, expected_serial=None):
            raise AssertionError("no reset may be sent after a failed record write")

        overview = {key: state[key] for key in
                    ("udid", "product", "hardware", "version", "build")}
        overview["lines"] = [state]
        item = {
            "state": state,
            "selector": carrier_app.normalized_selector(IMSI, ICCID),
            "digest": carrier_app.selector_digest(state),
            "payload": b"reset",
            "expected_live": {"bundle_identifier": state["bundle_identifier"],
                              "bundle_version": state["bundle_version"]},
            "expected": None, "expected_label": "общий профиль iOS",
        }
        original_save = carrier_app.save_binding

        def flaky(save_state, status, **kwargs):
            original_save(save_state, status, **kwargs)
            raise carrier_app.BuildError("record readback failed")

        with tempfile.TemporaryDirectory() as temp, \
                mock.patch.object(carrier_app, "state_root", return_value=Path(temp)), \
                mock.patch.object(carrier_app, "read_states", mock.AsyncMock(return_value=overview)), \
                mock.patch.object(carrier_app, "_read_states_waiting", mock.AsyncMock(return_value=overview)), \
                mock.patch.object(carrier_app, "watch_reset_answer", fake_watch), \
                mock.patch.object(carrier_app, "send_once", no_send), \
                mock.patch.object(carrier_app, "restart_once", mock.AsyncMock()), \
                mock.patch.object(carrier_app, "wait_for_reboot", mock.AsyncMock(return_value=True)), \
                mock.patch.object(carrier_app, "wait_for_reset", mock.AsyncMock(return_value=(set(), {}))), \
                mock.patch.object(carrier_app, "RESET_LOG_WAIT", 0):
            original_save(state, carrier_app.BINDING_UNBOUND,
                          reason="reset-confirmed", device=state)
            with mock.patch.object(carrier_app, "save_binding", flaky):
                with self.assertRaises(carrier_app.BuildError):
                    await carrier_app.execute_reset([item])
            binding = carrier_app.load_binding(state)
        self.assertEqual(binding["status"], carrier_app.BINDING_UNBOUND)

    async def test_proven_rejected_reset_leaves_no_record(self):
        code, _seen, binding = await self._run(carrier_app.InstallRejectedError("refused"))
        self.assertEqual(code, 2)
        self.assertIsNone(binding)


class PhotoDestructorTests(unittest.TestCase):
    def test_rounded_panel_images_use_the_safe_photo_class(self):
        import tkinter as tk
        from gui_app import THEMES
        from gui_polish import panel_corners
        root = tk.Tk(); root.withdraw(); self.addCleanup(root.destroy)
        tiles = panel_corners(root, THEMES['light'], radius=6)
        self.assertTrue(tiles)
        self.assertTrue(all(type(tile).__name__ == '_SafePhoto' for tile in tiles))

    def test_safe_photo_skips_the_tcl_delete_from_a_worker_thread(self):
        import gc
        import threading
        from PIL import Image, ImageTk
        root = tk.Tk(); root.withdraw(); self.addCleanup(root.destroy)
        calls = []
        original = ImageTk.PhotoImage.__del__

        def spy(photo):
            calls.append((threading.current_thread().name, id(photo)))
            original(photo)

        with mock.patch.object(ImageTk.PhotoImage, "__del__", spy):
            holder = {"photo": gui_app.safe_photo_image(Image.new("RGBA", (2, 2)), root)}
            target = id(holder["photo"])
            # Pillow keeps its own tkinter.PhotoImage; that object's destructor
            # must not reach Tcl from the worker either.
            inner = holder["photo"]._PhotoImage__photo

            def drop():
                # A reference-count drop, not a process-wide gc.collect():
                # collecting other windows' images from a worker would run
                # their (unsafe) Tcl destructors in this thread.
                holder["photo"] = None

            worker = threading.Thread(target=drop, daemon=True)
            worker.start(); worker.join(5)
            self.assertEqual([c for c in calls if c[1] == target], [],
                             "a worker thread must not call Tcl from __del__")
            self.assertIsNone(inner.name,
                              "the inner tkinter image must be neutralized in a worker")
            photo = gui_app.safe_photo_image(Image.new("RGBA", (2, 2)), root)
            main_id = id(photo)
            inner_main = photo._PhotoImage__photo
            del photo; gc.collect()
            self.assertIn(main_id, [c[1] for c in calls],
                          "the main thread still releases the Tcl image")
            self.assertIsNone(inner_main.name,
                              "the main thread deletes the Tcl image before its name is cleared")


class SendOnceLockTests(unittest.IsolatedAsyncioTestCase):
    """A password refusal at connect time is a proven pre-transfer refusal."""

    async def test_password_refusal_at_connect_keeps_cause_and_does_not_retry(self):
        from pymobiledevice3.exceptions import PasswordRequiredError
        from tools import install_prepared_pair as pair
        calls = []

        async def list_devices():
            return [SimpleNamespace(connection_type="USB", serial="SERIAL")]

        async def create_using_usbmux(**_kwargs):
            calls.append(True)
            raise PasswordRequiredError("Device is locked")

        with mock.patch("pymobiledevice3.usbmux.list_devices", list_devices), \
                mock.patch("pymobiledevice3.lockdown.create_using_usbmux", create_using_usbmux):
            with self.assertRaises(pair.PreTransferConnectionError) as caught:
                await pair.send_once(b"payload", expected_serial="SERIAL")
        self.assertIsInstance(caught.exception.__cause__, PasswordRequiredError)
        self.assertEqual(len(calls), 1)



_PREFS = None


def setUpModule():
    """Never read or write the developer's real preferences in tests."""
    global _PREFS
    from test_gui_backend import isolate_preferences
    _PREFS = isolate_preferences()
    _PREFS.start()


def tearDownModule():
    _PREFS.stop()


if __name__ == "__main__":
    unittest.main()
