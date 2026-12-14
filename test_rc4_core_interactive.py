"""Interactive core flows that need no phone: cache, download, restore, reset, audit."""
from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import carrier_app


def line(slot="kOne", bundle="com.apple.MTS_ru", version="73.0"):
    return {"slot": slot, "imsi": "250010000000001", "iccid": "8970100000000000011",
            "mcc": "250", "mnc": "01", "product": "iPhone16,1", "hardware": "D83AP",
            "version": "27.2.1", "build": "24B156",
            "bundle_identifier": bundle, "bundle_version": version}


class FakeIntegration:
    def __init__(self, rows, error=None, fail=()):
        self.rows = rows
        self.error = error
        self.fail = set(fail)
        self.provider_obj = mock.Mock()
        self.provider_obj.profiles.return_value = rows
        self.provider_obj.cached_bundle.return_value = None
        self.provider_obj.materialize.side_effect = self._materialize
        self.provider_obj.calls = []

    def provider(self):
        return self.provider_obj

    def last_error(self):
        return self.error

    def _materialize(self, row):
        self.provider_obj.calls.append(row["path"])
        if row["path"] in self.fail:
            raise RuntimeError("network")
        return Path("/tmp/prepared")


class DownloadTests(unittest.TestCase):
    def rows(self):
        return [{"path": "cdn/a", "label": "A 1.0", "identifier": "com.apple.A", "cdn": {}},
                {"path": "cdn/b", "label": "B 1.0", "identifier": "com.apple.B", "cdn": {}}]

    def run_download(self, integration, answer="DOWNLOAD"):
        target = {"product": "iPhone16,1", "hardware": "D83AP",
                  "version": "27.2.1", "build": "24B156"}
        output = io.StringIO()
        with mock.patch.object(carrier_app, "_cdn_integration", return_value=integration), \
                mock.patch("builtins.input", return_value=answer), \
                contextlib.redirect_stdout(output):
            code = carrier_app.download_all_interactive({}, target=target)
        return code, output.getvalue()

    def test_downloads_every_dynamic_package_and_reports_failures(self):
        integration = FakeIntegration(self.rows())
        code, out = self.run_download(integration)
        self.assertEqual(code, 0)
        self.assertEqual(integration.provider_obj.calls, ["cdn/a", "cdn/b"])
        self.assertIn("успешно 2", out)
        failing = FakeIntegration(self.rows(), fail={"cdn/b"})
        code, out = self.run_download(failing)
        self.assertEqual(code, 2)
        self.assertIn("ошибок 1", out)

    def test_cancel_and_unavailable_provider(self):
        integration = FakeIntegration(self.rows())
        self.assertEqual(self.run_download(integration, answer="")[0], 0)
        self.assertEqual(integration.provider_obj.calls, [])
        with mock.patch.object(carrier_app, "_cdn_integration", return_value=None):
            self.assertEqual(carrier_app.download_all_interactive({}, target={
                "product": "iPhone16,1", "hardware": "D83AP",
                "version": "27.2.1", "build": "24B156"}), 2)
        error = FakeIntegration([], error=RuntimeError("index"))
        code, out = self.run_download(error)
        self.assertEqual(code, 2)
        self.assertIn("динамический каталог", out)
        empty = FakeIntegration([])
        self.assertEqual(self.run_download(empty)[0], 0)


class CacheTests(unittest.TestCase):
    def run_cache(self, answer="CLEAR", safe=True):
        output = io.StringIO()
        with mock.patch("builtins.input", return_value=answer), \
                mock.patch.object(carrier_app, "_safe_cache_root", return_value=safe), \
                mock.patch.object(carrier_app.asyncio, "run", side_effect=lambda coro: (coro.close(), (_ for _ in ()).throw(RuntimeError("no phone")))[1]), \
                contextlib.redirect_stdout(output):
            code = carrier_app.cache_management_interactive({})
        return code, output.getvalue()

    def test_cache_clear_removes_only_the_cache_root(self):
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch("carrier_cdn.paths.cdn_cache_root", return_value=Path(temp)):
            (Path(temp) / "a").mkdir()
            (Path(temp) / "file").write_text("x")
            code, out = self.run_cache()
            self.assertEqual(code, 0)
            self.assertEqual(list(Path(temp).iterdir()), [])
            self.assertIn("очищен", out)

    def test_cache_cancel_unsafe_and_error_paths(self):
        self.assertEqual(self.run_cache(answer="")[0], 0)
        self.assertEqual(self.run_cache(safe=False)[0], 2)
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch("carrier_cdn.paths.cdn_cache_root", side_effect=OSError("denied")), \
                contextlib.redirect_stdout(io.StringIO()):
            with mock.patch("builtins.input", return_value="CLEAR"), \
                    mock.patch.object(carrier_app.asyncio, "run", side_effect=lambda coro: (coro.close(), (_ for _ in ()).throw(RuntimeError("no phone")))[1]):
                self.assertEqual(carrier_app.cache_management_interactive({}), 2)


class RestoreAndResetTests(unittest.TestCase):
    def test_restore_preflight_reports_missing_baseline(self):
        with mock.patch.object(carrier_app, "remember_baseline", return_value=None):
            result = carrier_app.restore_preflight([line()])
        self.assertIsNone(result[0]["baseline"])
        self.assertIsNone(result[0]["error"])

    def test_restore_preflight_reports_build_error(self):
        with mock.patch.object(carrier_app, "remember_baseline", side_effect=carrier_app.BuildError("bad")):
            result = carrier_app.restore_preflight([line()])
        self.assertIn("bad", result[0]["error"])

    def test_build_restore_plan_uses_saved_baseline(self):
        original = {"bundle_identifier": "com.apple.MTS_ru", "bundle_version": "73.0"}
        remember = mock.Mock(return_value=original)
        with mock.patch.object(carrier_app, "remember_baseline", remember), \
                mock.patch.object(carrier_app, "exact_profile", return_value={"identifier": "com.apple.MTS_ru",
                                                                             "version": "72.0", "path": "mts",
                                                                             "label": "MTS_ru 72.0"}), \
                mock.patch.object(carrier_app, "cached_rollback_package", return_value=None), \
                mock.patch.object(carrier_app, "already_active", return_value=False), \
                mock.patch.object(carrier_app, "audit_entry", return_value=None), \
                mock.patch.object(carrier_app, "prepare_package", return_value=Path("/tmp/pkg")), \
                mock.patch.object(carrier_app, "save_rollback_package", return_value=None):
            plan, notes = carrier_app.build_restore_plan([{}], [line()], allow_legacy_prompt=False)
        self.assertEqual(len(plan), 1)
        self.assertEqual(plan[0][1]["identifier"], "com.apple.MTS_ru")
        self.assertEqual(plan[0][1]["version"], "72.0")
        self.assertEqual(remember.call_args.args[0], line())

    def test_reset_interactive_cancels_and_confirms(self):
        overview = {"lines": [line()]}
        def run(coro):
            name = coro.cr_code.co_name
            coro.close()
            return overview if name == "read_states" else 0
        with mock.patch.object(carrier_app.asyncio, "run", side_effect=run), \
                mock.patch.object(carrier_app, "show_phone", return_value=(None, [line()])), \
                mock.patch.object(carrier_app, "choose_lines", return_value=[line()]), \
                mock.patch.object(carrier_app, "native_profile", return_value=None), \
                mock.patch.object(carrier_app, "reset_donor", return_value={"path": "mts", "identifier": "com.apple.MTS_ru"}), \
                mock.patch.object(carrier_app, "build_reset_payload", return_value=b"payload"), \
                mock.patch.object(carrier_app, "bundle_path", return_value=Path(".")), \
                contextlib.redirect_stdout(io.StringIO()):
            with mock.patch("builtins.input", return_value="no"):
                self.assertEqual(carrier_app.reset_interactive({}), 0)
            executed = mock.AsyncMock(return_value=0)
            with mock.patch("builtins.input", return_value="RESET"), \
                    mock.patch.object(carrier_app, "execute_reset", executed):
                self.assertEqual(carrier_app.reset_interactive({}), 0)
            items = executed.call_args.args[0]
            self.assertEqual(len(items), 1)
            self.assertIn("expected_live", items[0])


class AuditTests(unittest.TestCase):
    def test_audit_catalog_walks_available_donors(self):
        catalog = carrier_app.load_catalog()
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            carrier_app.audit_catalog(catalog)
        self.assertIn("Проверено профилей", output.getvalue())


if __name__ == "__main__":
    unittest.main()
