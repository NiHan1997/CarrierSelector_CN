"""Regressions for reboot waiting, 74.0 -> 73.0 downgrade, CommCenter reset logs,
unresolved binding locks, localization, and bridge progress.

All fixtures are strictly anonymized (no real UDIDs, serials, IMEIs, ICCIDs,
IMSIs, phone numbers, or personal paths). Core files under ``engine/core/`` are
never modified.
"""
from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
CORE_DIR = ROOT / "engine" / "core"
BRIDGE_DIR = ROOT / "engine" / "bridge"
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

import carrier_app as c  # noqa: E402
import i18n as ui_i18n  # noqa: E402
import ru_recommendations  # noqa: E402

CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")

SYNTH_DEVICE = {
    "udid": "00000000-0000000000000001",
    "product": "iPhone18,2",
    "hardware": "V54AP",
    "version": "27.3",
    "build": "24C69",
}

SYNTH_SIM1 = {
    **SYNTH_DEVICE,
    "slot": "kOne",
    "mcc": "250",
    "mnc": "99",
    "imsi": "250990000000001",
    "iccid": "8970199000000000001",
    "bundle_identifier": "com.apple.MTN_cy",
    "bundle_version": "74.0",
}

SYNTH_SIM2 = {
    **SYNTH_DEVICE,
    "slot": "kTwo",
    "mcc": "250",
    "mnc": "01",
    "imsi": "250010000000002",
    "iccid": "8970101000000000002",
    "bundle_identifier": "com.apple.Vodafone_tr",
    "bundle_version": "74.0",
}


def _plan_item(line: dict[str, object], identifier: str, version: str, *, exact: bool = False) -> dict[str, object]:
    return {
        "state": dict(line),
        "manifest": {
            "selector_sha256": c.selector_digest(line),
            "target": {"product": line["product"], "hardware": line["hardware"]},
        },
        "entry": {"bundle_identifier": identifier, "bundle_version": version},
        "exact": exact,
    }


def _overview(lines: list[dict[str, object]], *, udid: str | None = None) -> dict[str, object]:
    return {
        **SYNTH_DEVICE,
        "udid": udid or SYNTH_DEVICE["udid"],
        "lines": [dict(x) for x in lines],
    }


def _line_with_bundle(base: dict[str, object], identifier: str, version: str) -> dict[str, object]:
    return {**base, "bundle_identifier": identifier, "bundle_version": version}


class IsolatedStateMixin:
    def setUp(self) -> None:
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory(prefix="cs-reg-")
        self.state_dir = Path(self._tmp.name) / "state"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self._env_patch = mock.patch.dict(os.environ, {
            "CARRIER_SELECTOR_STATE_DIR": str(self.state_dir),
            "CARRIER_CDN_OFFLINE": "1",
        })
        self._env_patch.start()
        self._state_root_patch = mock.patch.object(c, "state_root", return_value=self.state_dir)
        self._state_root_patch.start()
        ru_recommendations.install_core_data(c)

    def tearDown(self) -> None:
        self._state_root_patch.stop()
        self._env_patch.stop()
        self._tmp.cleanup()
        super().tearDown()


class RealLogReplayTests(IsolatedStateMixin, unittest.TestCase):
    """Anonymized replay of the 2026-12-19 dual-line 74.0 -> 73.0 rollback incident."""

    def test_replay_74_to_73_reverts_to_builtin_and_stays_pending(self) -> None:
        # 1. Pre-incident: both SIMs bound on 74.0
        c.save_binding(SYNTH_SIM1, c.BINDING_BOUND, identity=SYNTH_SIM1, reason="install-verified")
        c.save_binding(SYNTH_SIM2, c.BINDING_BOUND, identity=SYNTH_SIM2, reason="install-verified")

        # 2. Expert downgrade 74.0 -> 73.0 marks both lines pending
        target1 = _line_with_bundle(SYNTH_SIM1, "com.apple.MTN_cy", "73.0")
        target2 = _line_with_bundle(SYNTH_SIM2, "com.apple.Vodafone_tr", "73.0")
        c.save_binding(SYNTH_SIM1, c.BINDING_PENDING, identity=target1, reason="dual-line-carrier-install")
        c.save_binding(SYNTH_SIM2, c.BINDING_PENDING, identity=target2, reason="dual-line-carrier-install")

        # 3. After reboot, CommCenter deleted the downgraded user bundles and fell back to built-in 74.0
        builtin1 = _line_with_bundle(SYNTH_SIM1, "com.apple.VimpelCom_ru", "74.0")
        builtin2 = _line_with_bundle(SYNTH_SIM2, "com.apple.MTS_ru", "74.0")
        items = [
            _plan_item(SYNTH_SIM1, "com.apple.MTN_cy", "73.0"),
            _plan_item(SYNTH_SIM2, "com.apple.Vodafone_tr", "73.0"),
        ]
        polls = 0

        async def fake_read(_timeout: float = 25):
            nonlocal polls
            polls += 1
            return _overview([builtin1, builtin2])

        with mock.patch.object(c, "_read_states_once", side_effect=fake_read), \
             mock.patch.object(c, "POLL_INTERVAL", 0.01), \
             mock.patch.object(c, "WAIT_NOTICE_INTERVAL", 0.02):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                verified, last_seen = asyncio.run(c.wait_for_plan(items, timeout=0.15))

        self.assertEqual(verified, {})
        self.assertGreaterEqual(polls, 2)
        d1 = c.selector_digest(SYNTH_SIM1)
        d2 = c.selector_digest(SYNTH_SIM2)
        self.assertEqual(last_seen[d1]["bundle_identifier"], "com.apple.VimpelCom_ru")
        self.assertEqual(last_seen[d2]["bundle_identifier"], "com.apple.MTS_ru")

        # 4. Both bindings stay pending and block blind resend until explicit RETRY or RESET
        self.assertTrue(c.has_unresolved_attempt(builtin1))
        self.assertTrue(c.has_unresolved_attempt(builtin2))
        with self.assertRaises(c.BuildError):
            c.refuse_unresolved_attempt(builtin1, "MTN_cy 74.0")
        # Explicit RETRY (allow=True) is permitted for install attempts
        with contextlib.redirect_stdout(io.StringIO()):
            c.refuse_unresolved_attempt(builtin1, "MTN_cy 74.0", allow=True)

        # 5. Re-installing 74.0 and verifying clears the pending lock
        c.save_binding(SYNTH_SIM1, c.BINDING_BOUND, identity=SYNTH_SIM1, reason="install-verified", after_send=True)
        c.save_binding(SYNTH_SIM2, c.BINDING_BOUND, identity=SYNTH_SIM2, reason="install-verified", after_send=True)
        self.assertFalse(c.has_unresolved_attempt(SYNTH_SIM1))
        self.assertFalse(c.has_unresolved_attempt(SYNTH_SIM2))

    def test_wait_for_plan_reports_connected_seen_profiles_during_wait(self) -> None:
        """BUG-1 fix: wait_for_plan prints remaining time, currently observed
        profiles, and expected targets whenever seen changes or every interval.
        """
        builtin1 = _line_with_bundle(SYNTH_SIM1, "com.apple.VimpelCom_ru", "74.0")
        items = [_plan_item(SYNTH_SIM1, "com.apple.MTN_cy", "73.0", exact=True)]

        async def fake_read(_timeout: float = 25):
            return _overview([builtin1])

        with mock.patch.object(c, "_read_states_once", side_effect=fake_read), \
             mock.patch.object(c, "POLL_INTERVAL", 0.01), \
             mock.patch.object(c, "WAIT_NOTICE_INTERVAL", 0.02):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                asyncio.run(c.wait_for_plan(items, timeout=0.12))

        output = buf.getvalue()
        self.assertIn("VimpelCom_ru 74.0", output, output)
        self.assertIn("MTN_cy 73.0", output, output)
        self.assertIn("осталось", output, output)
        en_output = ui_i18n.translate_log(output, ui_i18n.Translator("en"))
        self.assertIsNone(CYRILLIC_RE.search(en_output), en_output)
        self.assertIn("VimpelCom_ru 74.0", en_output, en_output)
        self.assertIn("MTN_cy 73.0", en_output, en_output)

    def test_wait_for_plan_does_not_abort_on_transient_builtin_profile(self) -> None:
        """BUG-1 safety: seeing built-in 74.0 briefly must not abort early."""
        builtin1 = _line_with_bundle(SYNTH_SIM1, "com.apple.VimpelCom_ru", "74.0")
        target1 = _line_with_bundle(SYNTH_SIM1, "com.apple.MTN_cy", "73.0")
        items = [_plan_item(SYNTH_SIM1, "com.apple.MTN_cy", "73.0", exact=True)]
        seq = [builtin1, builtin1, target1]
        idx = 0

        async def fake_read(_timeout: float = 25):
            nonlocal idx
            line = seq[min(idx, len(seq) - 1)]
            idx += 1
            return _overview([line])

        with mock.patch.object(c, "_read_states_once", side_effect=fake_read), \
             mock.patch.object(c, "POLL_INTERVAL", 0.01), \
             mock.patch.object(c, "WAIT_NOTICE_INTERVAL", 0.02):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                verified, _ = asyncio.run(c.wait_for_plan(items, timeout=0.5))

        self.assertEqual(idx, 3)
        self.assertEqual(len(verified), 1)


class DowngradePolicyTests(IsolatedStateMixin, unittest.TestCase):
    def test_downgrade_74_to_73_stock_refused_expert_warns_and_reset_allows(self) -> None:
        c.save_binding(SYNTH_SIM1, c.BINDING_BOUND, identity=SYNTH_SIM1, reason="install-verified")

        # Stock mode refuses downgrade over own active 74.0 package
        with self.assertRaises(c.BuildError) as ctx:
            c.refuse_downgrade_over_own_package(
                SYNTH_SIM1, "com.apple.MTN_cy", "73.0", "MTN_cy 73.0", expert=False
            )
        self.assertIn("74.0", str(ctx.exception))

        # Expert mode converts the downgrade block into an explicit warning
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            c.refuse_downgrade_over_own_package(
                SYNTH_SIM1, "com.apple.MTN_cy", "73.0", "MTN_cy 73.0", expert=True
            )
        self.assertIn("ВНИМАНИЕ", buf.getvalue())
        self.assertIn("экспертном режиме", buf.getvalue())

        # Confirmed RESET marks the line unbound and allows 73.0 even in stock mode
        c.save_binding(SYNTH_SIM1, c.BINDING_UNBOUND, reason="reset-confirmed")
        self.assertFalse(c.has_unresolved_attempt(SYNTH_SIM1))
        c.refuse_downgrade_over_own_package(
            SYNTH_SIM1, "com.apple.MTN_cy", "73.0", "MTN_cy 73.0", expert=False
        )


class RebootAndUsbReconnectTests(IsolatedStateMixin, unittest.TestCase):
    def test_fast_reboot_observed_immediately(self) -> None:
        calls = 0

        async def fake_list_devices():
            nonlocal calls
            calls += 1
            return []  # phone already left USB before first poll

        fake_usbmux = SimpleNamespace(list_devices=fake_list_devices)
        with mock.patch.dict(sys.modules, {"pymobiledevice3.usbmux": fake_usbmux}), \
             mock.patch.object(c, "POLL_INTERVAL", 0.01):
            result = asyncio.run(c.wait_for_reboot({SYNTH_DEVICE["udid"]}, timeout=0.5))
        self.assertTrue(result)
        self.assertEqual(calls, 1)

    def test_delayed_lockdown_after_unlock_succeeds(self) -> None:
        target = _line_with_bundle(SYNTH_SIM1, "com.apple.MTN_cy", "73.0")
        items = [_plan_item(SYNTH_SIM1, "com.apple.MTN_cy", "73.0")]
        attempts = 0

        async def fake_read(_timeout: float = 25):
            nonlocal attempts
            attempts += 1
            if attempts < 4:
                raise c.LostStateReading("lockdown temporarily busy")
            return _overview([target])

        with mock.patch.object(c, "_read_states_once", side_effect=fake_read), \
             mock.patch.object(c, "POLL_INTERVAL", 0.01):
            verified, _ = asyncio.run(c.wait_for_plan(items, timeout=1.0))

        self.assertEqual(attempts, 4)
        self.assertEqual(len(verified), 1)

    def test_double_usb_disconnect_and_foreign_udid_ignored(self) -> None:
        target = _line_with_bundle(SYNTH_SIM1, "com.apple.MTN_cy", "73.0")
        items = [_plan_item(SYNTH_SIM1, "com.apple.MTN_cy", "73.0")]
        sequence = [
            OSError("usb drop 1"),
            _overview([target], udid="00000000-00000000000000FF"),  # foreign phone
            c.LostStateReading("usb drop 2"),
            _overview([target]),  # expected phone returns
        ]
        idx = 0

        async def fake_read(_timeout: float = 25):
            nonlocal idx
            item = sequence[min(idx, len(sequence) - 1)]
            idx += 1
            if isinstance(item, BaseException):
                raise item
            return item

        with mock.patch.object(c, "_read_states_once", side_effect=fake_read), \
             mock.patch.object(c, "POLL_INTERVAL", 0.01):
            verified, _ = asyncio.run(c.wait_for_plan(items, timeout=1.0))

        self.assertEqual(idx, 4)
        self.assertEqual(len(verified), 1)
        only_line = next(iter(verified.values()))
        self.assertEqual(only_line["udid"], SYNTH_DEVICE["udid"])

    def test_return_with_reverted_74_is_never_counted_as_success_exact(self) -> None:
        items = [_plan_item(SYNTH_SIM1, "com.apple.MTN_cy", "73.0", exact=True)]

        async def fake_read(_timeout: float = 25):
            return _overview([SYNTH_SIM1])  # still 74.0

        with mock.patch.object(c, "_read_states_once", side_effect=fake_read), \
             mock.patch.object(c, "POLL_INTERVAL", 0.01):
            verified, last_seen = asyncio.run(c.wait_for_plan(items, timeout=0.08))

        self.assertEqual(verified, {})
        self.assertEqual(last_seen[c.selector_digest(SYNTH_SIM1)]["bundle_version"], "74.0")

    def test_return_with_reverted_74_default_exact_rejects_73_target(self) -> None:
        """BUG-3 fix: wait_for_plan defaults to exact=True when item omits 'exact'."""
        item = _plan_item(SYNTH_SIM1, "com.apple.MTN_cy", "73.0")
        item.pop("exact", None)

        async def fake_read(_timeout: float = 25):
            return _overview([SYNTH_SIM1])  # still 74.0

        with mock.patch.object(c, "_read_states_once", side_effect=fake_read), \
             mock.patch.object(c, "POLL_INTERVAL", 0.01):
            verified, last_seen = asyncio.run(c.wait_for_plan([item], timeout=0.08))

        self.assertEqual(verified, {})
        self.assertEqual(last_seen[c.selector_digest(SYNTH_SIM1)]["bundle_version"], "74.0")


class CommCenterResetEvidenceTests(unittest.TestCase):
    SELECTOR = "250010000000001_ID-8970101000000000001_ID-.bundle"

    def _base_evidence(self, baseline: datetime) -> dict[str, object]:
        return {"baseline_ts": baseline, "last_entry_ts": baseline}

    def test_deleting_bundle_without_kinstallresult_confirms_reset(self) -> None:
        t0 = datetime(2026, 12, 19, 9, 0, 0, tzinfo=timezone.utc)
        ev = self._base_evidence(t0)
        msg = f"Deleting Bundle at /System/Library/Carrier Bundles/iPhone/{self.SELECTOR}"
        c._note_reset_message(msg, self.SELECTOR, ev, after_send=True, event_time=t0 + timedelta(seconds=2))
        self.assertTrue(ev.get("removed"))
        self.assertTrue(c.reset_confirmed(ev, True, SYNTH_SIM1, True))

    def test_contradictory_kinstallresult_true_fails_closed(self) -> None:
        t0 = datetime(2026, 12, 19, 9, 0, 0, tzinfo=timezone.utc)
        ev = self._base_evidence(t0)
        msg_del = f"Deleting Bundle at /System/Library/Carrier Bundles/iPhone/{self.SELECTOR}"
        c._note_reset_message(msg_del, self.SELECTOR, ev, after_send=True, event_time=t0 + timedelta(seconds=2))
        # Even without a valid timestamp, a positive kInstallResult must block confirmation.
        c._note_reset_message('{"kInstallResult": true}', self.SELECTOR, ev, after_send=True, event_time=None)
        self.assertTrue(ev.get("generic_result"))
        self.assertFalse(c.reset_confirmed(ev, True, SYNTH_SIM1, True))

    def test_stream_disconnect_or_changed_format_fails_closed(self) -> None:
        t0 = datetime(2026, 12, 19, 9, 0, 0, tzinfo=timezone.utc)
        ev = self._base_evidence(t0)
        # Renamed/unexpected CommCenter wording must never confirm deletion.
        msg = f"Removed carrier package {self.SELECTOR} ok"
        c._note_reset_message(msg, self.SELECTOR, ev, after_send=True, event_time=t0 + timedelta(seconds=5))
        self.assertFalse(ev.get("removed"))
        self.assertFalse(c.reset_confirmed(ev, True, SYNTH_SIM1, True))

    def test_out_of_order_duplicates_and_foreign_selector_ignored(self) -> None:
        t0 = datetime(2026, 12, 19, 9, 0, 0, tzinfo=timezone.utc)
        ev = self._base_evidence(t0)
        # Stale timestamp (<= baseline) must not confirm
        msg_del = f"Deleting Bundle at Carrier Bundles/iPhone/{self.SELECTOR}"
        c._note_reset_message(msg_del, self.SELECTOR, ev, after_send=True, event_time=t0)
        self.assertFalse(ev.get("removed"))
        self.assertTrue(ev.get("unproven_time"))
        # Foreign selector suffix/prefix must not confirm
        msg_foreign = f"Deleting Bundle at Carrier Bundles/iPhone/{self.SELECTOR}.backup"
        c._note_reset_message(msg_foreign, self.SELECTOR, ev, after_send=True, event_time=t0 + timedelta(seconds=3))
        self.assertFalse(ev.get("removed"))
        msg_prefix = f"Deleting Bundle at Carrier Bundles/iPhone/Telia_dk{self.SELECTOR}"
        c._note_reset_message(msg_prefix, self.SELECTOR, ev, after_send=True, event_time=t0 + timedelta(seconds=4))
        self.assertFalse(ev.get("removed"))
        # Exact fresh duplicate confirms cleanly
        c._note_reset_message(msg_del, self.SELECTOR, ev, after_send=True, event_time=t0 + timedelta(seconds=5))
        c._note_reset_message(msg_del, self.SELECTOR, ev, after_send=True, event_time=t0 + timedelta(seconds=6))
        self.assertTrue(ev.get("removed"))
        self.assertTrue(c.reset_confirmed(ev, True, SYNTH_SIM1, True))


class UnresolvedLockAndLocalizationTests(IsolatedStateMixin, unittest.TestCase):
    def test_matching_live_profile_does_not_clear_pending_lock(self) -> None:
        c.save_binding(SYNTH_SIM1, c.BINDING_PENDING, identity=SYNTH_SIM1, reason="carrier-install")
        self.assertTrue(c.has_unresolved_attempt(SYNTH_SIM1))
        with self.assertRaises(c.BuildError) as ctx:
            c.refuse_unresolved_attempt(SYNTH_SIM1, "MTN_cy 74.0")
        msg = str(ctx.exception)
        self.assertIn("MTN_cy 74.0", msg)
        self.assertIn("отправлено, результат неизвестен", msg)
        self.assertIn("Совпадение текущего профиля с отправленным подтверждением не считается", msg)

    def test_unresolved_message_translated_to_en_without_cyrillic(self) -> None:
        """BUG-2 & BUG-4 fix: unresolved_attempt_message() translates cleanly to
        EN with zero Cyrillic, keeps technical bundle names intact, and GUI
        output removes legacy console 'Пункт 4' / 'пункт 3' in both RU and EN.
        """
        import gui_backend
        c.save_binding(SYNTH_SIM1, c.BINDING_PENDING, identity=SYNTH_SIM1, reason="carrier-install")
        binding = c.unresolved_binding(SYNTH_SIM1)
        assert binding is not None
        builtin_line = _line_with_bundle(SYNTH_SIM1, "com.apple.VimpelCom_ru", "74.0")
        raw = c.unresolved_attempt_message(builtin_line, "MTS_ru 74.0", binding)
        self.assertIsNotNone(CYRILLIC_RE.search(raw))
        gui_ru = gui_backend.gui_message(raw)
        self.assertNotIn("Пункт 4", gui_ru)
        self.assertNotIn("пункт 3", gui_ru)
        for source_text in (raw, gui_ru):
            en_text = ui_i18n.translate_log(source_text, ui_i18n.Translator("en"))
            self.assertIsNone(CYRILLIC_RE.search(en_text), f"Cyrillic leaked into EN: {en_text}")
            self.assertIn("MTN_cy 74.0", en_text)
            self.assertIn("VimpelCom_ru 74.0", en_text)
            self.assertIn("MTS_ru 74.0", en_text)
            self.assertIn("RESET", en_text)
            self.assertIn("RETRY", en_text)
            self.assertNotIn("Item 4", en_text)
            self.assertNotIn("item 3", en_text)

    def test_wait_plan_rollback_diagnostic_translates_to_en(self) -> None:
        ru_diag = (
            "iPhone ответил после перезагрузки, но оставил другие профили — "
            "вероятное отклонение или откат версии (запись попытки остаётся pending)."
        )
        en_diag = ui_i18n.translate_log(ru_diag, ui_i18n.Translator("en"))
        self.assertIsNone(CYRILLIC_RE.search(en_diag), en_diag)
        self.assertIn("pending", en_diag.lower())


class RetryDisplayAndDedupTests(unittest.TestCase):
    """Regressions for the 4 display/UX defects observed in the 2026-12-19 13:38 log."""

    def test_retry_block_ru_and_en_have_no_gluing_tautology_or_utc_leak(self) -> None:
        import gui_backend

        raw_lines = [
            "ВНИМАНИЕ: такой же план уже запускался (2026-12-19 08:39 UTC) и не был подтверждён.",
            "  Последний этап: перезагрузка выполнена, профили не подтверждены.",
            "  Сейчас на iPhone:",
            "    SIM 1: MTN_cy 74.0 (нужен MTN_cy 73.0)",
            "    SIM 2: Vodafone_tr 74.0 (нужен Vodafone_tr 73.0)",
            "RETRY разрешает повтор только тогда, когда запись этой попытки уже разрешена.",
            "Сама перезагрузка и совпадение текущего профиля с отправленным запрет не снимают:",
            "ответьте Q, проверьте профили пунктом 4, при необходимости выполните сброс",
            "пунктом 3 — он снимает запрет и записывает SIM как свободную.",
            "Для повторной отправки введите RETRY (или Q):",
        ]
        raw_block = "\n".join(raw_lines)
        gui_block = gui_backend.gui_message(raw_block)
        expected_local = ui_i18n._format_utc_to_local("2026-12-19 08:39")

        for source in (raw_block, gui_block):
            ru_out = ui_i18n.translate_log(source, ui_i18n.Translator("ru"))
            self.assertNotIn("профили главный экран", ru_out)
            self.assertNotIn("сброс раздел", ru_out)
            self.assertNotIn("уже разрешена", ru_out)
            self.assertNotIn("Пункт 4", ru_out)
            self.assertNotIn("пункт 3", ru_out)
            self.assertNotIn("(2026-12-19 08:39 UTC)", ru_out)
            self.assertIn(expected_local, ru_out)
            self.assertIn("MTN_cy 73.0", ru_out)
            self.assertIn("Vodafone_tr 73.0", ru_out)

            en_out = ui_i18n.translate_log(source, ui_i18n.Translator("en"))
            self.assertIsNone(CYRILLIC_RE.search(en_out), en_out)
            self.assertNotIn("(2026-12-19 08:39 UTC)", en_out)
            self.assertIn(expected_local, en_out)
            self.assertIn("MTN_cy 73.0", en_out)
            self.assertIn("Vodafone_tr 73.0", en_out)
            self.assertIn("RESET", en_out)
            self.assertIn("Reset bindings", en_out)

        # Raw input string itself stays unchanged with UTC.
        self.assertIn("(2026-12-19 08:39 UTC)", raw_block)

    def test_adapter_request_collapses_ios_warning_pair_and_dedupes_second_phase(self) -> None:
        import adapter as adapter_mod

        class DummyWriter:
            def __init__(self) -> None:
                self.events: list[dict] = []

            def enqueue(self, obj: dict) -> bool:
                self.events.append(obj)
                return True

        dummy_adapter = SimpleNamespace(
            translator=ui_i18n.Translator("ru"),
            language="ru",
            writer=DummyWriter(),
        )
        req1 = adapter_mod.Request(1, "bind", {}, dummy_adapter)
        short_w = "ВНИМАНИЕ: Пакет из iOS 27.2.1; текущая iOS 27.3 (24C69) — возможна несовместимость.\n"
        cache_w = "ВНИМАНИЕ: Кеш: пакет из iOS 27.2.1 (24B156), текущая iOS 27.3 (24C69) — возможна несовместимость.\n"
        downgrade1 = "ВНИМАНИЕ: на SIM 1 сейчас активен ранее установленный пакет MTN_cy 74.0, а MTN_cy 73.0 — более старая версия.\n"
        downgrade2 = "ВНИМАНИЕ: на SIM 2 сейчас активен ранее установленный пакет Vodafone_tr 74.0, а Vodafone_tr 73.0 — более старая версия.\n"

        # Phase 1: build_plan emits pair + downgrade warnings for SIM 1 and SIM 2
        req1.emit(short_w)
        req1.emit(cache_w)
        req1.emit(downgrade1)
        req1.emit(short_w)
        req1.emit(cache_w)
        req1.emit(downgrade2)
        # Phase 2: execute_plan repeats identical warnings after 'План:'
        req1.emit("План:\n")
        req1.emit(short_w)
        req1.emit(cache_w)
        req1.emit(downgrade1)
        req1.emit(downgrade2)
        req1.flush_buffered_warnings()

        texts = [e["text"].strip() for e in dummy_adapter.writer.events]
        # Short line without build 24B156 is collapsed when paired with cache line.
        self.assertEqual(sum("Пакет из iOS 27.2.1;" in t for t in texts), 0, texts)
        # Second-phase duplicate cache line is suppressed; SIM 1 + SIM 2 lines in phase 1 kept.
        self.assertEqual(sum("24B156" in t for t in texts), 2, texts)
        # Both SIM downgrade warnings appear exactly once (not duplicated in phase 2).
        self.assertEqual(sum("MTN_cy 74.0" in t for t in texts), 1, texts)
        self.assertEqual(sum("Vodafone_tr 74.0" in t for t in texts), 1, texts)
        # Raw field is preserved verbatim on every emitted event.
        self.assertTrue(all("raw" in e for e in dummy_adapter.writer.events))

        # A brand-new Request must still emit warnings again (not muted globally).
        req2 = adapter_mod.Request(2, "bind", {}, dummy_adapter)
        before = len(dummy_adapter.writer.events)
        req2.emit(short_w)
        req2.flush_buffered_warnings()
        new_events = dummy_adapter.writer.events[before:]
        self.assertEqual(len(new_events), 1)
        self.assertIn("Пакет из iOS 27.2.1;", new_events[0]["text"])
        self.assertEqual(new_events[0]["raw"], short_w)

    def test_adapter_new_request_reemits_cache_and_downgrade_warnings(self) -> None:
        import adapter as adapter_mod

        class DummyWriter:
            def __init__(self) -> None:
                self.events: list[dict] = []

            def enqueue(self, obj: dict) -> bool:
                self.events.append(obj)
                return True

        dummy_adapter = SimpleNamespace(
            translator=ui_i18n.Translator("ru"),
            language="ru",
            writer=DummyWriter(),
        )
        cache_w = "ВНИМАНИЕ: Кеш: пакет из iOS 27.2.1 (24B156), текущая iOS 27.3 (24C69) — возможна несовместимость.\n"
        downgrade1 = "ВНИМАНИЕ: на SIM 1 сейчас активен ранее установленный пакет MTN_cy 74.0, а MTN_cy 73.0 — более старая версия.\n"

        req1 = adapter_mod.Request(1, "bind", {}, dummy_adapter)
        req1.emit(cache_w)
        req1.emit(downgrade1)
        req1.emit("План:\n")
        req1.emit(cache_w)
        req1.emit(downgrade1)
        req1.flush_buffered_warnings()
        req1_texts = [e["text"] for e in dummy_adapter.writer.events]
        self.assertEqual(sum("24B156" in t for t in req1_texts), 1)
        self.assertEqual(sum("MTN_cy 74.0" in t for t in req1_texts), 1)

        req2 = adapter_mod.Request(2, "bind", {}, dummy_adapter)
        before = len(dummy_adapter.writer.events)
        req2.emit(cache_w)
        req2.emit(downgrade1)
        req2.flush_buffered_warnings()
        req2_texts = [e["text"] for e in dummy_adapter.writer.events[before:]]
        self.assertEqual(sum("24B156" in t for t in req2_texts), 1)
        self.assertEqual(sum("MTN_cy 74.0" in t for t in req2_texts), 1)

    def test_adapter_ask_flushes_buffered_warning_and_matches_retry_on_raw_prompt(self) -> None:
        import adapter as adapter_mod

        short_w = "ВНИМАНИЕ: Пакет из iOS 27.2.1; текущая iOS 27.3 (24C69) — возможна несовместимость.\n"
        raw_prompt = "Для повторной отправки введите RETRY (или Q):"

        for lang in ("ru", "en"):
            events: list[dict] = []

            class DummyWriter:
                lost = False

                def enqueue(self, obj: dict) -> bool:
                    events.append(obj)
                    return True

            dummy_adapter = SimpleNamespace(
                translator=ui_i18n.Translator(lang),
                language=lang,
                writer=DummyWriter(),
                core=SimpleNamespace(scrub=lambda s: str(s)),
                gui_polish=SimpleNamespace(
                    confirmation_text=lambda p: ("Повторить отправку", "Подтвердите действие."),
                    confirmation_summary=lambda t: str(t),
                    read_usb_ids=lambda: ["00000000-0000000000000001"],
                ),
                last_usb_ids=["00000000-0000000000000001"],
                engine=SimpleNamespace(last_read_usb_id="00000000-0000000000000001", snapshot={}),
                args=SimpleNamespace(test_cancel_confirm_ms=30),
                _translator_for=lambda code: ui_i18n.Translator(code),
                _confirm_cards_i18n={},
            )
            req = adapter_mod.Request(10, "bind", {}, dummy_adapter)
            req.emit(short_w)
            # Warning is still buffered before ask().
            self.assertEqual(events, [])
            approved = req.ask(raw_prompt, "SIM 1: MTN_cy 74.0 (нужен MTN_cy 73.0)")
            self.assertFalse(approved)
            self.assertGreaterEqual(len(events), 2)
            self.assertEqual(events[0]["type"], "log")
            self.assertEqual(events[0]["raw"], short_w)
            confirm = events[1]
            self.assertEqual(confirm["type"], "confirm")
            self.assertEqual(confirm["kind"], "RETRY")
            self.assertEqual(confirm["raw_prompt"], raw_prompt)
            self.assertIn("RETRY", confirm["raw_prompt"])
            self.assertNotIn("введите RETRY", confirm["prompt"])
            if lang == "en":
                self.assertNotIn("RETRY", confirm["prompt"])
                self.assertIsNone(CYRILLIC_RE.search(events[0]["text"]), events[0]["text"])
                self.assertIsNone(CYRILLIC_RE.search(confirm["prompt"]), confirm["prompt"])
                self.assertIsNone(CYRILLIC_RE.search(confirm["title"]), confirm["title"])
                self.assertIsNone(CYRILLIC_RE.search(confirm["instruction"]), confirm["instruction"])

    def test_adapter_worker_flushes_buffered_warning_on_exception(self) -> None:
        import threading
        import adapter as adapter_mod

        short_w = "ВНИМАНИЕ: Пакет из iOS 27.2.1; текущая iOS 27.3 (24C69) — возможна несовместимость.\n"
        order: list[tuple[str, dict]] = []

        class DummyWriter:
            def enqueue(self, obj: dict) -> bool:
                order.append(("event", obj))
                return True

            def enqueue_final(self, obj: dict) -> bool:
                order.append(("final", obj))
                return True

        fake_adapter = SimpleNamespace(
            translator=ui_i18n.Translator("en"),
            language="en",
            writer=DummyWriter(),
            core=SimpleNamespace(
                BuildError=type("BuildError", (Exception,), {}),
                explain_error=lambda exc: str(exc),
                scrub=lambda s: str(s),
                error_code=lambda exc: "",
            ),
            _active_lock=threading.Lock(),
            _active=None,
            _finish_engine_language=lambda: None,
        )
        req = adapter_mod.Request(7, "bind", {}, fake_adapter)
        fake_adapter._active = req

        def failing_execute(r):
            r.emit(short_w)
            self.assertEqual(order, [])
            raise RuntimeError("synthetic failure")

        fake_adapter.execute = failing_execute
        fake_adapter._send = lambda r, data=None, error=None: fake_adapter.writer.enqueue_final(
            {"id": r.id, "type": "final", "success": error is None, "message": str(error or "")}
        )
        adapter_mod.Adapter._worker(fake_adapter, req)
        self.assertEqual([kind for kind, _ in order], ["event", "final"])
        self.assertEqual(order[0][1]["type"], "log")
        self.assertEqual(order[0][1]["raw"], short_w)
        self.assertIsNone(CYRILLIC_RE.search(order[0][1]["text"]), order[0][1]["text"])
        self.assertFalse(order[1][1]["success"])
        self.assertIsNone(fake_adapter._active)

    def test_retry_utc_format_respects_timezone_and_preserves_raw_utc(self) -> None:
        import time

        if not hasattr(time, "tzset"):
            self.skipTest("time.tzset() unavailable on this platform")
        old_tz = os.environ.get("TZ")
        raw_line = "ВНИМАНИЕ: такой же план уже запускался (2026-12-19 08:39 UTC) и не был подтверждён."
        cases = (
            ("UTC", "2026-12-19 08:39 (UTC+00:00)"),
            ("Europe/Moscow", "2026-12-19 11:39 (UTC+03:00)"),
            ("America/New_York", "2026-12-19 03:39 (UTC-05:00)"),
        )
        try:
            for tz_name, expected_local in cases:
                os.environ["TZ"] = tz_name
                time.tzset()
                actual = ui_i18n._format_utc_to_local("2026-12-19 08:39")
                self.assertEqual(actual, expected_local, tz_name)
                ru_out = ui_i18n.translate_log(raw_line, ui_i18n.Translator("ru"))
                en_out = ui_i18n.translate_log(raw_line, ui_i18n.Translator("en"))
                self.assertIn(expected_local, ru_out)
                self.assertIn(expected_local, en_out)
                self.assertNotIn("(2026-12-19 08:39 UTC)", ru_out)
                self.assertNotIn("(2026-12-19 08:39 UTC)", en_out)
                self.assertIsNone(CYRILLIC_RE.search(en_out), en_out)
                self.assertIn("(2026-12-19 08:39 UTC)", raw_line)
        finally:
            if old_tz is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old_tz
            time.tzset()

    def test_en_purity_for_mcc250_expert_and_saved_jsonl_plus_locales_valid(self) -> None:
        self.assertEqual(ui_i18n.validate_locales(), [])
        en_data = json.loads((ROOT / "engine" / "locales" / "en.json").read_text(encoding="utf-8"))
        en_cyr = {k: v for k, v in en_data.items() if isinstance(v, str) and CYRILLIC_RE.search(v)}
        self.assertEqual(en_cyr, {"language.russian": "Русский"})

        en_tr = ui_i18n.Translator("en")
        jsonl = "\n".join(
            [
                json.dumps(
                    {
                        "event": "bind",
                        "mcc": "250",
                        "expert_mode": True,
                        "message": "★ Рекомендуемый для МТС (MCC 250): VoLTE и SMS; пропишите APN internet.mts.ru",
                    },
                    ensure_ascii=False,
                ),
                json.dumps(
                    {
                        "event": "retry",
                        "message": "ВНИМАНИЕ: такой же план уже запускался (2026-12-19 08:39 UTC) и не был подтверждён.",
                    },
                    ensure_ascii=False,
                ),
            ]
        )
        translated = ui_i18n.translate_log_json(jsonl, en_tr)
        for line in translated.splitlines():
            rec = json.loads(line)
            msg = rec["message"]
            self.assertIsNone(CYRILLIC_RE.search(msg), msg)
            self.assertNotIn("★", msg, msg)
            self.assertNotIn("internet.mts.ru", msg, msg)
            self.assertNotIn("APN", msg, msg)

    def test_confirmed_reset_clears_unresolved_lock(self) -> None:
        c.save_binding(SYNTH_SIM1, c.BINDING_PENDING, identity=SYNTH_SIM1, reason="carrier-install")
        self.assertTrue(c.has_unresolved_attempt(SYNTH_SIM1))
        c.save_binding(SYNTH_SIM1, c.BINDING_UNBOUND, reason="reset-confirmed")
        self.assertFalse(c.has_unresolved_attempt(SYNTH_SIM1))


if __name__ == "__main__":
    unittest.main()
