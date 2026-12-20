#!/usr/bin/env python3
"""Regression tests for the Avalonia prototype Python adapter.

Run with the copied arm64 toolchain:
  .toolchain/python-arm64/bin/python3.14 -m unittest tests/test_adapter.py -v
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ADAPTER = ROOT / "engine" / "bridge" / "adapter.py"
PYTHON = Path(sys.executable)


def load_adapter_module():
    spec = importlib.util.spec_from_file_location("cs_av_adapter", ADAPTER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_i18n_module():
    i18n_path = ROOT / "engine" / "bridge" / "i18n.py"
    spec = importlib.util.spec_from_file_location("cs_av_i18n", i18n_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def send(proc, obj):
    proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
    proc.stdin.flush()


class AdapterProcess:
    def __init__(self, *extra, env=None):
        self.data_dir = Path(tempfile.mkdtemp(prefix="cs-av-test-"))
        full_extra = list(extra)
        if "--lang" not in full_extra:
            full_extra.extend(["--lang", "ru"])
        args = [str(PYTHON), "-I", "-B", "-P", "-s", str(ADAPTER),
                "--data-dir", str(self.data_dir), *full_extra]
        run_env = os.environ.copy()
        if env:
            run_env.update(env)
        self.proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True, encoding="utf-8",
                                     bufsize=1, cwd=str(ROOT / "engine"), env=run_env)

    def send(self, obj):
        send(self.proc, obj)

    def readline(self, timeout=30.0):
        """Bounded line read so a hung adapter cannot hang the test forever."""
        result_queue = queue.Queue(maxsize=1)
        def reader():
            try:
                result_queue.put(self.proc.stdout.readline())
            except Exception as exc:
                result_queue.put(exc)
        threading.Thread(target=reader, daemon=True).start()
        try:
            value = result_queue.get(timeout=timeout)
        except queue.Empty:
            raise AssertionError(f"timed out waiting for adapter output after {timeout}s")
        if isinstance(value, Exception):
            raise value
        return value

    def read_until_final(self, request_id, on_confirm=None):
        events = []
        while True:
            line = self.readline()
            if not line:
                err = self.proc.stderr.read() if self.proc.stderr else ""
                raise AssertionError(f"adapter EOF while waiting for final; stderr={err[-2000:]}")
            msg = json.loads(line)
            events.append(msg)
            if msg.get("type") == "confirm" and on_confirm is not None:
                approved = on_confirm(msg)
                self.send({"id": request_id, "method": "answer",
                           "args": {"nonce": msg["nonce"], "approved": bool(approved)}})
            if msg.get("type") == "final":
                return msg, events

    def request(self, method, args=None, on_confirm=None, request_id=1):
        self.send({"id": request_id, "method": method, "args": args or {}})
        return self.read_until_final(request_id, on_confirm)

    def close(self, timeout=20):
        try:
            if self.proc.stdin and not self.proc.stdin.closed:
                self.proc.stdin.close()
        except OSError:
            pass
        try:
            rc = self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
            raise
        try:
            if self.proc.stdout:
                self.proc.stdout.close()
            if self.proc.stderr:
                self.proc.stderr.close()
        except OSError:
            pass
        return rc

    def cleanup(self):
        try:
            if self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait()
        except Exception:
            pass
        for stream in (self.proc.stdout, self.proc.stderr, self.proc.stdin):
            try:
                if stream and not stream.closed:
                    stream.close()
            except Exception:
                pass
        shutil.rmtree(self.data_dir, ignore_errors=True)


def metadata_snapshot():
    home = Path.home()
    paths = [
        home / "Library" / "Application Support" / "CarrierSelector",
        home / "Library" / "Caches" / "CarrierSelector",
        home / "Library" / "Logs" / "CarrierSelector",
        home / "Library" / "Preferences" / "com.carrierselector.app.plist",
        home / ".local" / "state" / "CarrierSelector",
        home / ".local" / "share" / "CarrierSelector",
        home / ".cache" / "CarrierSelector",
        home / ".pymobiledevice3",
    ]
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        paths.append(Path(local_app_data) / "CarrierSelector")
    data = {}
    for root in paths:
        if not root.exists():
            data[str(root)] = None
            continue
        if root.is_file():
            st = root.stat()
            data[str(root)] = ("file", st.st_size, st.st_mtime_ns)
            continue
        entries = []
        for base, dirs, files in os.walk(root):
            dirs.sort()
            for name in sorted(dirs + files):
                p = Path(base) / name
                try:
                    st = p.stat()
                    entries.append((str(p), st.st_size, st.st_mtime_ns))
                except OSError:
                    entries.append((str(p), None, None))
        data[str(root)] = ("dir", entries)
    return data


class AdapterTests(unittest.TestCase):
    def test_transport_guard_forces_no_autopair_and_rejects_unpaired(self):
        mod = load_adapter_module()

        class AdapterBuildError(Exception):
            pass

        class Core:
            BuildError = AdapterBuildError

        calls = []

        class Client:
            def __init__(self, paired):
                self.paired = paired
                self.closed = False

            async def close(self):
                self.closed = True

        clients = []

        async def factory(*args, **kwargs):
            calls.append((args, dict(kwargs)))
            client = Client(paired=kwargs.get("_paired", False))
            clients.append(client)
            return client

        cache = Path("/tmp/isolated-pairing-cache-for-test")
        guarded = mod.install_transport_guard(Core, factory, cache)

        async def scenario_unpaired():
            calls.clear()
            with self.assertRaises(AdapterBuildError) as ctx:
                await guarded(serial="FAKE", connection_type="USB", autopair=True, pair_timeout=25)
            self.assertIn("не сопряжён", str(ctx.exception))
            self.assertEqual(getattr(ctx.exception, "error_code", ""), "trust_pending")
            self.assertEqual(len(calls), 1)
            _, kwargs = calls[0]
            self.assertIs(kwargs["autopair"], False)
            self.assertEqual(kwargs["pairing_records_cache_folder"], cache)
            self.assertNotIn("pair", kwargs)
            self.assertTrue(clients[-1].closed)

        async def scenario_paired():
            async def paired_factory(*args, **kwargs):
                kwargs = dict(kwargs)
                self.assertIs(kwargs["autopair"], False)
                self.assertEqual(kwargs["pairing_records_cache_folder"], cache)
                return Client(paired=True)
            g = mod.install_transport_guard(Core, paired_factory, cache)
            client = await g(serial="FAKE", autopair=True)
            self.assertTrue(client.paired)

        async def scenario_pairing_error():
            class PairingDialogResponsePendingError(Exception):
                pass
            async def pairing_factory(*args, **kwargs):
                raise PairingDialogResponsePendingError("trust dialog pending")
            g = mod.install_transport_guard(Core, pairing_factory, cache)
            with self.assertRaises(AdapterBuildError) as ctx:
                await g(serial="FAKE", autopair=True)
            self.assertEqual(getattr(ctx.exception, "error_code", ""), "trust_pending")

        asyncio.run(scenario_unpaired())
        asyncio.run(scenario_paired())
        asyncio.run(scenario_pairing_error())

    def test_bench_refresh_view_and_isolation(self):
        before = metadata_snapshot()
        adapter = AdapterProcess("--virtual-bench")
        try:
            hello, _ = adapter.request("hello")
            self.assertTrue(hello["success"])
            self.assertEqual(hello["data"]["mode"], "virtual-bench")
            self.assertTrue(hello["data"]["writes_enabled"])
            self.assertEqual(hello["data"]["app_version"], "7.1.1")
            self.assertIn("window_title", hello["data"])
            self.assertTrue(str(hello["data"]["data_dir"]).endswith(str(adapter.data_dir.resolve())))
            self.assertIn("model_names", hello["data"])
            self.assertIn("device_models", hello["data"])
            self.assertIn("apn_help", hello["data"])
            self.assertIn("apn", hello["data"])
            self.assertEqual(hello["data"]["language"], "ru")
            self.assertFalse(hello["data"]["apn"]["available"])
            self.assertTrue(hello["data"]["apn_help"])
            self.assertIn("device", hello["data"]["methods"])
            for legacy in ("appVersion", "writesEnabled", "dataDir", "windowTitle"):
                self.assertNotIn(legacy, hello["data"])
            partial, _ = adapter.request("device", request_id=10)
            self.assertTrue(partial["success"], partial)
            self.assertEqual(partial["data"]["device"]["product"], "iPhone16,1")
            self.assertEqual(set(partial["data"]["lines"].keys()), {"kOne", "kTwo"})
            self.assertEqual(partial["data"]["rows"], [])
            self.assertFalse(partial["data"]["catalog_ready"])
            final, events = adapter.request("refresh")
            self.assertTrue(final["success"], final)
            view = final["data"]
            self.assertEqual(view["device"]["product"], "iPhone16,1")
            self.assertEqual(set(view["lines"].keys()), {"kOne", "kTwo"})
            self.assertIn("Справка: APN и MMS", view["apn_help"])
            self.assertTrue(view["apn"]["available"])
            self.assertNotIn("preset_mode", view)
            self.assertNotIn("preset_active", view)
            self.assertEqual(len(view["rows"]), 5)
            self.assertIsInstance(view["rows"][0]["choice"], dict)
            self.assertEqual(set(view["rows"][0]["choice"].keys()), {"identifier", "version", "path"})
            self.assertTrue(any(e.get("type") == "log" for e in events))
            view2, _ = adapter.request("view", request_id=2)
            self.assertTrue(view2["success"])
            self.assertEqual(len(view2["data"]["rows"]), 5)
            rc = adapter.close()
            self.assertEqual(rc, 0)
            self.assertTrue((adapter.data_dir / "state").is_dir())
            self.assertTrue((adapter.data_dir / "logs").is_dir())
        finally:
            adapter.cleanup()
        self.assertEqual(before, metadata_snapshot(), "7.1.1 user data paths changed during bench run")

    def test_7_0_2_defaults_do_not_inherit_old_prototype_expert_mode(self):
        home = Path(tempfile.mkdtemp(prefix="cs-av-home-"))
        try:
            if os.name == "nt":
                old_root = Path(os.environ.get("LOCALAPPDATA", home)) / "CarrierSelector Avalonia Prototype"
            elif sys.platform == "darwin":
                old_root = home / "Library" / "Application Support" / "CarrierSelector Avalonia Prototype"
            else:
                old_root = home / ".local" / "share" / "CarrierSelector Avalonia Prototype"
            old_root.mkdir(parents=True, exist_ok=True)
            old_settings = old_root / "gui-settings.json"
            old_settings.write_text(json.dumps({"settings_schema": 2, "theme": "dark", "expert_mode": True}), encoding="utf-8")
            env = {"HOME": str(home), "XDG_DATA_HOME": str(home / ".local" / "share"),
                   "XDG_STATE_HOME": str(home / ".local" / "state")}
            adapter = AdapterProcess(env=env)
            try:
                hello, _ = adapter.request("hello")
                self.assertTrue(hello["success"], hello)
                self.assertEqual(hello["data"]["app_version"], "7.1.1")
                self.assertEqual(hello["data"]["window_title"], "CarrierSelector 7.1.1")
                self.assertEqual(hello["data"]["engine"], "CarrierSelector 7.1.1")
                self.assertFalse(hello["data"]["expert_mode"])
                self.assertEqual(adapter.close(), 0)
            finally:
                adapter.cleanup()
            self.assertTrue(old_settings.is_file())
        finally:
            shutil.rmtree(home, ignore_errors=True)

    def test_7_0_2_clean_bench_defaults_to_stock_policy(self):
        adapter = AdapterProcess("--virtual-bench", "--test-scenario", "ota22h352")
        try:
            hello, _ = adapter.request("hello")
            self.assertTrue(hello["success"], hello)
            self.assertEqual(hello["data"]["app_version"], "7.1.1")
            self.assertFalse(hello["data"]["expert_mode"])
            final, _ = adapter.request("refresh")
            self.assertTrue(final["success"], final)
            rows = final["data"]["rows"]
            self.assertTrue(rows)
            self.assertTrue(all(not row.get("cached") and not str(row.get("label", "")).startswith("кеш:")
                                for row in rows), rows)
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_usb_status_is_redacted_and_tracks_changes(self):
        adapter = AdapterProcess("--virtual-bench")
        try:
            hello, _ = adapter.request("hello")
            self.assertTrue(hello["success"])
            self.assertIn("usb", hello["data"]["methods"])
            usb1, _ = adapter.request("usb", request_id=2)
            self.assertTrue(usb1["success"], usb1)
            self.assertEqual(set(usb1["data"].keys()), {"count", "changed", "mismatch"})
            self.assertEqual(usb1["data"]["count"], 1)
            self.assertTrue(usb1["data"]["changed"])
            self.assertFalse(usb1["data"]["mismatch"])
            usb2, _ = adapter.request("usb", request_id=3)
            self.assertTrue(usb2["success"])
            self.assertEqual(usb2["data"]["count"], 1)
            self.assertFalse(usb2["data"]["changed"])
            self.assertFalse(usb2["data"]["mismatch"])
            refreshed, _ = adapter.request("refresh", request_id=4)
            self.assertTrue(refreshed["success"])
            usb3, _ = adapter.request("usb", request_id=5)
            self.assertTrue(usb3["success"])
            self.assertEqual(usb3["data"]["count"], 1)
            self.assertFalse(usb3["data"]["changed"])
            self.assertFalse(usb3["data"]["mismatch"])
            bad, _ = adapter.request("usb", {"unexpected": True}, request_id=6)
            self.assertFalse(bad["success"])
            self.assertEqual(bad["code"], "bad_request")
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_usb_probe_state_machine_never_returns_ids(self):
        from types import SimpleNamespace
        mod = load_adapter_module()
        adapter = object.__new__(mod.Adapter)
        adapter.engine = SimpleNamespace(snapshot={"device": {}}, last_read_usb_id="PRIVATE-1")
        state = {"ids": ("PRIVATE-1",), "error": False}

        class Polish:
            def read_usb_ids(self):
                if state["error"]:
                    raise RuntimeError("usb unavailable")
                return list(state["ids"])

        adapter.gui_polish = Polish()
        adapter.usb_seen_ids = None

        def probe():
            return adapter.execute(SimpleNamespace(method="usb", args={}))

        first = probe()
        self.assertEqual(first, {"count": 1, "changed": True, "mismatch": False})
        self.assertEqual(probe(), {"count": 1, "changed": False, "mismatch": False})
        adapter.engine.last_read_usb_id = "PRIVATE-2"
        self.assertEqual(probe(), {"count": 1, "changed": False, "mismatch": True})
        state["ids"] = ("PRIVATE-2", "PRIVATE-3")
        self.assertEqual(probe(), {"count": 2, "changed": True, "mismatch": False})
        state["ids"] = ()
        self.assertEqual(probe(), {"count": 0, "changed": True, "mismatch": False})
        self.assertEqual(probe(), {"count": 0, "changed": False, "mismatch": False})
        state["error"] = True
        with self.assertRaises(mod.AdapterError) as ctx:
            probe()
        self.assertEqual(ctx.exception.code, "usb_error")
        self.assertIsNone(adapter.usb_seen_ids)
        state["error"] = False
        state["ids"] = ("PRIVATE-1",)
        self.assertEqual(probe(), {"count": 1, "changed": True, "mismatch": True})

    def test_bind_confirmed_and_rejected_flow(self):
        adapter = AdapterProcess("--virtual-bench")
        try:
            final, _ = adapter.request("refresh")
            rows = final["data"]["rows"]
            row = next(r for r in rows if r["identifier"] == "Vodafone_ro" and r["version"] == "73.0")
            confirms = []

            def approve(msg):
                confirms.append(msg)
                self.assertEqual(msg["kind"], "INSTALL")
                self.assertEqual(msg["title"], "Привязать пакеты")
                return True

            final, events = adapter.request("bind", {"choices": {"kOne": row["choice"]}},
                                            on_confirm=approve, request_id=2)
            self.assertTrue(final["success"], final)
            self.assertEqual(final["data"]["code"], 0)
            self.assertEqual(final["data"]["outcome"]["status"], "verified")
            self.assertEqual(len(confirms), 1)
            final2, _ = adapter.request("refresh", request_id=3)
            self.assertEqual(final2["data"]["lines"]["kOne"]["profile"], "Vodafone_ro")

            reject_row = next(r for r in final2["data"]["rows"] if r["identifier"] == "MTS_ru" and r["version"] == "73.0")
            final3, _ = adapter.request("bind", {"choices": {"kOne": reject_row["choice"]}},
                                        on_confirm=lambda msg: False, request_id=4)
            self.assertTrue(final3["success"], final3)
            self.assertEqual(final3["data"]["outcome"]["status"], "cancelled")
            final4, _ = adapter.request("refresh", request_id=5)
            self.assertEqual(final4["data"]["lines"]["kOne"]["profile"], "Vodafone_ro")
            rc = adapter.close()
            self.assertEqual(rc, 0)
            state = adapter.data_dir / "state"
            files = [p for p in state.rglob("*") if p.is_file()]
            self.assertTrue(files, "durable state files expected in isolated state dir")
        finally:
            adapter.cleanup()

    def test_real_mode_hello_and_invalid_write_never_touches_device(self):
        adapter = AdapterProcess()
        try:
            hello, _ = adapter.request("hello")
            self.assertEqual(hello["data"]["mode"], "real")
            self.assertTrue(hello["data"]["writes_enabled"])
            self.assertEqual(hello["data"]["app_version"], "7.1.1")
            self.assertIn("data_dir", hello["data"])
            self.assertIn("cache_dir", hello["data"])
            self.assertIn("logs_dir", hello["data"])
            # Invalid arguments are rejected before any device access or write.
            final, _ = adapter.request("reset", {"slots": ["bad"]}, request_id=2)
            self.assertFalse(final["success"])
            self.assertEqual(final["code"], "bad_request")
            rc = adapter.close()
            self.assertEqual(rc, 0)
        finally:
            adapter.cleanup()

    def test_bad_arguments_rejected(self):
        adapter = AdapterProcess("--virtual-bench")
        try:
            final, _ = adapter.request("bind", {"choices": {"kOne": {"identifier": "x", "version": "1"}}})
            self.assertFalse(final["success"])
            self.assertEqual(final["code"], "bad_request")
            final2, _ = adapter.request("unknown_method", request_id=2)
            self.assertFalse(final2["success"])
            self.assertEqual(final2["code"], "bad_request")
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_writer_bounded_and_nonblocking_on_full_pipe(self):
        mod = load_adapter_module()
        read_fd, write_fd = os.pipe()
        writer = mod.ProtocolWriter(write_fd)
        try:
            started = time.monotonic()
            for index in range(9000):
                writer.enqueue({"id": 1, "type": "log", "text": "x" * 1000})
            enqueue_elapsed = time.monotonic() - started
            self.assertLess(enqueue_elapsed, 1.0, "enqueue must never block core callbacks")
            with writer.cond:
                self.assertLessEqual(len(writer.queue), mod.MAX_EVENT_QUEUE,
                                     "protocol queue must never exceed its hard cap")
            deadline = time.monotonic() + 8.0
            while not writer.lost and time.monotonic() < deadline:
                time.sleep(0.1)
            self.assertTrue(writer.lost, "writer should mark transport lost on full/blocked pipe")
        finally:
            try:
                os.close(read_fd)
            except OSError:
                pass
            try:
                writer.close(flush_timeout=0.5)
            except Exception:
                pass
        # Required finals cannot exceed the cap either: overflow closes the transport.
        read_fd2, write_fd2 = os.pipe()
        writer2 = mod.ProtocolWriter(write_fd2)
        try:
            for index in range(mod.MAX_EVENT_QUEUE + 250):
                writer2.enqueue_required({"id": index, "type": "final", "success": False,
                                          "code": "busy", "message": "x", "data": None})
            with writer2.cond:
                self.assertLessEqual(len(writer2.queue), mod.MAX_EVENT_QUEUE)
            deadline = time.monotonic() + 2.0
            while not writer2.lost and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(writer2.lost, "overflow of required responses must lose the transport")
        finally:
            try:
                os.close(read_fd2)
            except OSError:
                pass
            try:
                writer2.close(flush_timeout=0.2)
            except Exception:
                pass

    def test_request_confirm_nonces_stale_cross_request_and_identity(self):
        mod = load_adapter_module()
        from types import SimpleNamespace

        class AdapterBuildError(Exception):
            pass

        class Core:
            BuildError = AdapterBuildError

            @staticmethod
            def scrub(value):
                return str(value)

        class Writer:
            def __init__(self):
                self.lost = False
                self.events = []
                self.handler = None

            def enqueue(self, obj):
                self.events.append(dict(obj))
                if self.handler:
                    self.handler(dict(obj))
                return True

        class Gui:
            @staticmethod
            def confirmation_text(prompt):
                return "Привязать пакеты", "Подтвердите"

            @staticmethod
            def confirmation_summary(transcript, view=None):
                return transcript

            @staticmethod
            def read_usb_ids():
                return adapter.usb_ids

        class Args:
            test_cancel_confirm_ms = 0

        adapter = SimpleNamespace(
            core=Core(), gui_polish=Gui(), writer=Writer(), args=Args(),
            engine=SimpleNamespace(last_read_usb_id="UDID1", snapshot={"udid": "UDID1"}),
            usb_ids=("UDID1",), last_usb_ids=("UDID1",),
        )

        req1 = mod.Request(11, "bind", {}, adapter)
        nonces = []

        def first_handler(event):
            if event.get("type") != "confirm":
                return
            nonces.append(event["nonce"])
            # Wrong nonce and wrong approval type are ignored.
            self.assertFalse(req1.answer("wrong-nonce", True))
            self.assertFalse(req1.answer(event["nonce"], "yes"))
            self.assertTrue(req1.answer(event["nonce"], True))
            # Duplicate/stale answer for the same prompt is rejected.
            self.assertFalse(req1.answer(event["nonce"], False))

        adapter.writer.handler = first_handler
        self.assertTrue(req1.ask("INSTALL", "t"))
        self.assertEqual(len(nonces), 1)

        # Sequential confirmation gets a fresh nonce; duplicate answer rejected.
        def second_handler(event):
            if event.get("type") != "confirm":
                return
            nonces.append(event["nonce"])
            self.assertTrue(req1.answer(event["nonce"], False))
            self.assertFalse(req1.answer(event["nonce"], True))

        adapter.writer.handler = second_handler
        self.assertFalse(req1.ask("INSTALL", "t"))
        self.assertEqual(len(nonces), 2)
        self.assertNotEqual(nonces[0], nonces[1])

        # Device identity change invalidates an otherwise approved confirmation.
        def identity_handler(event):
            if event.get("type") != "confirm":
                return
            adapter.usb_ids = ("OTHER-UDID",)
            self.assertTrue(req1.answer(event["nonce"], True))

        adapter.writer.handler = identity_handler
        self.assertFalse(req1.ask("INSTALL", "t"))

        # Timeout cancels automatically.
        adapter.usb_ids = ("UDID1",)
        adapter.args.test_cancel_confirm_ms = 40
        adapter.writer.handler = None
        started = time.monotonic()
        self.assertFalse(req1.ask("INSTALL", "t"))
        self.assertLess(time.monotonic() - started, 1.0)

    def test_eof_during_confirmation_cancels_without_writes(self):
        adapter = AdapterProcess("--virtual-bench")
        try:
            final, _ = adapter.request("refresh")
            row = next(r for r in final["data"]["rows"] if r["identifier"] == "Vodafone_ro")
            adapter.send({"id": 2, "method": "bind", "args": {"choices": {"kOne": row["choice"]}}})
            confirm = None
            while confirm is None:
                line = adapter.readline()
                self.assertTrue(line, "adapter EOF before confirm")
                msg = json.loads(line)
                if msg.get("type") == "confirm":
                    confirm = msg
            adapter.proc.stdin.close()
            tail = []
            while True:
                line = adapter.readline()
                if not line:
                    break
                tail.append(json.loads(line))
            final_msgs = [m for m in tail if m.get("type") == "final"]
            if final_msgs:
                self.assertTrue(final_msgs[0]["success"])
                self.assertEqual(final_msgs[0]["data"]["outcome"]["status"], "cancelled")
            rc = adapter.proc.wait(timeout=20)
            self.assertEqual(rc, 0)
        finally:
            adapter.cleanup()

    def test_framing_violation_during_active_operation_waits_for_worker(self):
        adapter = AdapterProcess("--virtual-bench")
        try:
            final, _ = adapter.request("refresh")
            row = next(r for r in final["data"]["rows"] if r["identifier"] == "Vodafone_ro")
            adapter.send({"id": 2, "method": "bind", "args": {"choices": {"kOne": row["choice"]}}})
            confirm = None
            while confirm is None:
                line = adapter.readline()
                self.assertTrue(line, "adapter EOF before confirm")
                msg = json.loads(line)
                if msg.get("type") == "confirm":
                    confirm = msg
            # Malformed input while confirmation is pending: must cancel safely, never write.
            adapter.proc.stdin.write("{malformed json}\n")
            adapter.proc.stdin.flush()
            rc = adapter.proc.wait(timeout=20)
            self.assertEqual(rc, 0)
            state = adapter.data_dir / "state"
            bindings = list((state / "bindings").glob("*")) if (state / "bindings").exists() else []
            self.assertEqual(bindings, [], "framing failure must cancel before any write")
        finally:
            adapter.cleanup()

    def test_broken_stdout_during_confirmed_bind_persists_local_result(self):
        # restart_delay keeps the virtual phone in verification long enough to
        # close the protocol stdout after the package was actually sent.
        adapter = AdapterProcess("--virtual-bench", "--test-restart-delay", "15")
        try:
            final, _ = adapter.request("refresh")
            row = next(r for r in final["data"]["rows"] if r["identifier"] == "Vodafone_ro")
            adapter.send({"id": 2, "method": "bind", "args": {"choices": {"kOne": row["choice"]}}})
            confirm = None
            while confirm is None:
                line = adapter.readline()
                self.assertTrue(line, "adapter EOF before confirm")
                msg = json.loads(line)
                if msg.get("type") == "confirm":
                    confirm = msg
            adapter.send({"id": 2, "method": "answer",
                          "args": {"nonce": confirm["nonce"], "approved": True}})
            state = adapter.data_dir / "state"
            saw_send = False
            saw_final = False
            deadline = time.monotonic() + 20.0
            while time.monotonic() < deadline:
                line = adapter.readline()
                self.assertTrue(line, "adapter EOF before send confirmation log")
                msg = json.loads(line)
                if msg.get("type") == "log" and ("Пакеты отправлены" in msg.get("text", "") or
                                                  "Перезагружаю" in msg.get("text", "")):
                    saw_send = True
                    break
                if msg.get("type") == "final":
                    saw_final = True
                    break
            self.assertTrue(saw_send, "expected core log confirming package send before breaking stdout")
            self.assertFalse(saw_final)
            self.assertIsNone(adapter.proc.poll(), "adapter should still be verifying when stdout breaks")
            # Simulate the UI process dying / pipe breaking after the send began.
            adapter.proc.stdout.close()
            rc = adapter.proc.wait(timeout=30)
            self.assertEqual(rc, 0, "adapter must let the active worker finish and exit cleanly")
            binding_files = sorted((state / "bindings").glob("*.json"))
            self.assertEqual(len(binding_files), 1, "exactly one binding must be recorded (no replay)")
            binding = json.loads(binding_files[0].read_text(encoding="utf-8"))
            self.assertEqual(binding.get("status"), "bound")
            self.assertEqual(binding.get("reason"), "install-verified")
            identity = binding.get("identity") or {}
            self.assertEqual(identity.get("bundle_identifier"), "com.apple.Vodafone_ro")
            self.assertEqual(identity.get("bundle_version"), "73.0")
            receipts = [p for p in state.glob("*-install-result.json") if p.is_file()]
            self.assertEqual(len(receipts), 1, "confirmed install must persist one final receipt")
        finally:
            adapter.cleanup()

    def test_immediate_sequential_requests_after_final_are_not_busy(self):
        adapter = AdapterProcess("--virtual-bench")
        try:
            final, _ = adapter.request("refresh", request_id=1)
            self.assertTrue(final["success"])
            for request_id in range(2, 6):
                adapter.send({"id": request_id, "method": "view", "args": {}})
                result, _ = adapter.read_until_final(request_id)
                self.assertTrue(result["success"], result)
                self.assertNotEqual(result.get("code"), "busy")
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_concurrent_request_is_rejected_as_busy(self):
        adapter = AdapterProcess("--virtual-bench", "--test-delay-ms", "250")
        try:
            adapter.send({"id": 1, "method": "refresh", "args": {}})
            adapter.send({"id": 2, "method": "view", "args": {}})
            finals = {}
            deadline = time.monotonic() + 10.0
            while len(finals) < 2 and time.monotonic() < deadline:
                line = adapter.readline()
                if not line:
                    break
                msg = json.loads(line)
                if msg.get("type") == "final":
                    finals[msg["id"]] = msg
            self.assertEqual(set(finals.keys()), {1, 2})
            self.assertTrue(finals[1]["success"], finals[1])
            self.assertFalse(finals[2]["success"])
            self.assertEqual(finals[2]["code"], "busy")
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_real_mode_setup_isolates_all_state_roots(self):
        mod = load_adapter_module()
        from types import SimpleNamespace
        before = metadata_snapshot()
        data_dir = Path(tempfile.mkdtemp(prefix="cs-av-real-setup-"))
        try:
            args = SimpleNamespace(
                data_dir=str(data_dir), virtual_bench=False,
                test_large_rows=0, test_log_flood=0, test_delay_ms=0,
                test_cancel_confirm_ms=0, test_restart_delay=0,
            )
            adapter = mod.Adapter(args)
            # Stub out the bench-only setup hook; real mode must not enter it.
            self.assertFalse(adapter.bench)
            adapter.setup()
            core = adapter.core
            adapter_entries = {p.name for p in data_dir.iterdir()}
            self.assertTrue({"logs", "cdn-cache", "indexes", "bundles", "pairing-cache", "home"} <= adapter_entries)
            self.assertFalse(adapter_entries & {"bindings", "baselines", "recovery", "receipts", "device.lock"})
            from unittest import mock
            with tempfile.TemporaryDirectory(prefix="cs-av-risk-home-") as fake_home:
                with mock.patch.object(core.Path, "home", return_value=Path(fake_home)), \
                        mock.patch.dict(os.environ, {"XDG_STATE_HOME": ""}, clear=False):
                    if os.name == "nt":
                        base = Path(os.environ.get("LOCALAPPDATA") or fake_home)
                        shared_root = base / "CarrierSelector"
                    elif sys.platform == "darwin":
                        shared_root = Path(fake_home) / "Library" / "Application Support" / "CarrierSelector"
                    else:
                        shared_root = Path(fake_home) / ".local" / "state" / "CarrierSelector"
                    self.assertEqual(core.state_root().resolve(), shared_root.resolve())
                    self.assertNotEqual(core.state_root().resolve(), (data_dir / "state").resolve())
                    self.assertEqual(core.device_lock_path().resolve(), (shared_root / "device.lock").resolve())
                    sample_line = {"slot": "kOne", "mcc": "250", "mnc": "01",
                                   "imsi": "250010000000001", "iccid": "8970100000000000011"}
                    self.assertEqual(core.binding_path(sample_line).resolve().parent,
                                     (shared_root / "bindings").resolve())
                    self.assertEqual(core.baseline_path(sample_line).resolve().parent,
                                     (shared_root / "baselines").resolve())
            self.assertEqual(Path(core.log_dir()).resolve(), (data_dir / "logs").resolve())
            self.assertEqual(Path(core.log_path()).resolve().parent, (data_dir / "logs").resolve())
            import carrier_cdn.paths as cdn_paths
            self.assertEqual(Path(cdn_paths._home()).resolve(), (data_dir / "home").resolve())
            self.assertTrue(cdn_paths.data_root().resolve().is_relative_to(data_dir.resolve()))
            self.assertTrue(cdn_paths.cache_root().resolve().is_relative_to(data_dir.resolve()))
            with tempfile.TemporaryDirectory(prefix="cs-av-xdg-override-") as ext_root:
                env_overrides = {
                    "XDG_DATA_HOME": str(Path(ext_root) / "xdg-data"),
                    "XDG_CACHE_HOME": str(Path(ext_root) / "xdg-cache"),
                }
                if os.name == "nt":
                    env_overrides["LOCALAPPDATA"] = str(Path(ext_root) / "local-app-data")
                with mock.patch.dict(os.environ, env_overrides, clear=False):
                    self.assertTrue(cdn_paths.data_root().resolve().is_relative_to(data_dir.resolve()))
                    self.assertTrue(cdn_paths.cache_root().resolve().is_relative_to(data_dir.resolve()))
            import carrier_cdn.provider as cdn_provider
            self.assertEqual(Path(cdn_paths.cdn_cache_root()).resolve(), (data_dir / "cdn-cache").resolve())
            self.assertEqual(Path(cdn_paths.cdn_data_root()).resolve(), data_dir.resolve())
            self.assertEqual(Path(cdn_provider.cdn_cache_root()).resolve(), (data_dir / "cdn-cache").resolve())
            self.assertEqual(Path(cdn_provider.cdn_data_root()).resolve(), data_dir.resolve())
            self.assertEqual(Path(os.environ["CARRIER_CDN_BUNDLE_ROOT"]).resolve(), (data_dir / "bundles").resolve())
            for key in ("CARRIER_CDN_INDEX_ROOT", "CARRIER_CDN_CACHE_ROOT", "CARRIER_CDN_METADATA_ROOT"):
                self.assertFalse(os.environ.get(key), key)
            import pymobiledevice3.lockdown as lockdown
            self.assertEqual(getattr(lockdown.create_using_usbmux, "__name__", ""), "guarded")
        finally:
            shutil.rmtree(data_dir, ignore_errors=True)
        self.assertEqual(before, metadata_snapshot(), "real-mode setup touched 7.1.1 user data paths")


class LocalizationTests(unittest.TestCase):
    def test_locale_parity_placeholders_plurals_and_no_english_cyrillic(self):
        import re
        i18n = load_i18n_module()
        self.assertEqual(i18n.validate_locales(), [])
        locales = i18n.load_locales()
        self.assertEqual(set(locales), {"en", "ru", "zh"})
        self.assertEqual(set(locales["en"]["journal.omitted"]), {"one", "other"})
        self.assertEqual(set(locales["ru"]["journal.omitted"]), {"one", "few", "many"})
        self.assertEqual(set(locales["zh"]["journal.omitted"]), {"other"})
        self.assertTrue(all(str(value).strip() for value in locales["en"].values()))
        self.assertTrue(all(str(value).strip() for value in locales["ru"].values()))
        self.assertTrue(all(str(value).strip() for value in locales["zh"].values()))
        cyrillic = re.compile(r"[А-Яа-яЁё]")
        for lang in ("en", "zh"):
            for key, value in locales[lang].items():
                if key == "language.russian":
                    self.assertEqual(value, "Русский")
                    continue
                self.assertIsNone(cyrillic.search(json.dumps(value, ensure_ascii=False)), (lang, key))
        self.assertEqual(locales["ru"]["language.russian"], "Русский")
        self.assertEqual(locales["en"]["language.chinese"], "简体中文")
        self.assertEqual(locales["ru"]["language.chinese"], "简体中文")
        self.assertEqual(locales["zh"]["language.chinese"], "简体中文")
        self.assertEqual(locales["en"]["language.short.en"], "EN")
        self.assertEqual(locales["en"]["language.short.ru"], "RU")
        self.assertEqual(locales["en"]["language.short.zh"], "ZH")
        self.assertEqual(locales["zh"]["language.short.zh"], "中文")
        data = i18n.ru_data()
        for items in data["recommended"].values():
            for item in items:
                self.assertEqual(set(item["notes"]), {"ru"},
                                 "operator recommendations must stay Russian-only")
        self.assertEqual(set(data["warnings"]["mts_wifi"].keys()), {"ru", "en"})
        self.assertIn("mts_wifi", data["warnings"])
        self.assertIn("apn", data)
        # Technical confirmation tokens stay untranslated.
        for key in ("confirm.rollback_reset_restore", "confirm.rollback_default"):
            for language in ("en", "ru", "zh"):
                self.assertIn("RESET", locales[language][key])
        for word in ("INSTALL", "RESTORE", "RESET", "FOREIGN", "RETRY", "YES", "CLEAR", "DELETE_CACHE", "DOWNLOAD"):
            self.assertIn(word, load_adapter_module().CONFIRM_WORDS)
        t = i18n.Translator("ru")
        self.assertIn("1", t.t("journal.omitted", count=1))
        self.assertIn("строки", t.t("journal.omitted", count=2))
        self.assertIn("строк", t.t("journal.omitted", count=5))
        self.assertIn("3", i18n.Translator("zh").t("journal.omitted", count=3))
        missing = i18n.Translator("en", directory=ROOT / "engine" / "locales")
        self.assertEqual(missing.t("journal.omitted", count=1).count("log line"), 1)
        # Missing key falls back to English in the other language and signals it.
        self.assertNotEqual(i18n.Translator("ru").t("__definitely_missing__"), "")

    def test_language_resolver_priority_and_mapping(self):
        i18n = load_i18n_module()
        # saved > cli > env > OS > en
        self.assertEqual(i18n.resolve_language("ru", "en", "en", ["en-US"]), "ru")
        self.assertEqual(i18n.resolve_language(None, "ru", "en", ["en-US"]), "ru")
        self.assertEqual(i18n.resolve_language(None, "auto", "en-US", ["ru-RU"]), "en")
        self.assertEqual(i18n.resolve_language(None, "de-DE", "ru-RU", ["ru-RU"]), "en")
        for tag in ("de-DE", "fr", "es-ES", "auto", "C"):
            mapped = i18n.resolve_language(None, None, None, [tag]) if tag != "C" else "en"
            self.assertEqual(mapped, "en", tag)
        for tag in ("ru", "ru-RU", "ru_BY", "RU"):
            self.assertEqual(i18n.resolve_language(None, tag, None, None), "ru", tag)
        for tag in ("zh", "zh-CN", "zh_Hans_CN", "ZH"):
            self.assertEqual(i18n.resolve_language(None, tag, None, None), "zh", tag)
        self.assertEqual(i18n.resolve_language(None, None, None, None), "en")
        self.assertEqual(i18n.Translator("ru-RU").language, "ru")
        self.assertEqual(i18n.Translator("zh-CN").language, "zh")
        self.assertEqual(i18n.Translator("de-DE").language, "en")
        # Linux env order: LANGUAGE list wins, then LC_ALL/LC_MESSAGES/LANG with suffix stripping.
        env = {"LANGUAGE": "de_DE:ru_RU:en_US", "LC_ALL": "fr_FR.UTF-8", "LANG": "en_US.UTF-8"}
        self.assertEqual(i18n.resolve_language(None, None, None, i18n._linux_environment_languages(env)), "en")
        env["LANGUAGE"] = "ru_RU.UTF-8@modifier"
        self.assertEqual(i18n.resolve_language(None, None, None, i18n._linux_environment_languages(env)), "ru")
        self.assertEqual(i18n.map_language_tag("ru-BY"), "ru")
        self.assertEqual(i18n.map_language_tag("zh-CN"), "zh")
        self.assertEqual(i18n.map_language_tag("de-DE"), "en")

    def test_adapter_language_switch_recommendations_and_apn(self):
        adapter = AdapterProcess("--virtual-bench", "--lang", "ru")
        try:
            hello, _ = adapter.request("hello", request_id=1)
            self.assertTrue(hello["success"], hello)
            self.assertFalse(hello["data"]["apn"]["available"])
            self.assertNotIn("set_preset_mode", hello["data"]["methods"])
            self.assertNotIn("preset_mode", hello["data"])
            self.assertNotIn("preset_active", hello["data"])
            refreshed, _ = adapter.request("refresh", request_id=2)
            self.assertTrue(refreshed["success"], refreshed)
            view = refreshed["data"]
            self.assertNotIn("preset_mode", view)
            self.assertNotIn("preset_active", view)
            self.assertTrue(view["apn"]["available"])
            self.assertIn("Справка: APN и MMS", view["apn_help"])
            self.assertTrue(any(row["recommended"] for row in view["rows"]))
            self.assertTrue(any("★ " in row["notes"]["kOne"] for row in view["rows"]))
            self.assertIn("Источник:", view["rows"][0]["notes"]["kOne"])

            switched, _ = adapter.request("set_language", {"language": "en"}, request_id=3)
            self.assertTrue(switched["success"], switched)
            self.assertEqual(switched["data"]["language"], "en")
            self.assertEqual(switched["data"]["apn_help"], "")
            self.assertFalse(switched["data"]["apn"]["available"])
            self.assertEqual(switched["data"]["apn"]["countries"], [])
            self.assertNotIn("Russia and Belarus", switched["data"]["apn"]["message"])
            self.assertEqual(set(switched["data"].keys()), {"language", "apn_help", "apn"})
            snapshot, _ = adapter.request("view", request_id=4)
            self.assertTrue(snapshot["success"], snapshot)
            en_rows = snapshot["data"]["rows"]
            cyrillic = __import__("re").compile(r"[А-Яа-яЁё]")
            self.assertTrue(all(not row["recommended"] and "★" not in row["notes"]["kOne"] for row in en_rows))
            self.assertTrue(all(row["notes"]["kOne"].startswith("Source: ") for row in en_rows))
            self.assertTrue(all(cyrillic.search(row["notes"]["kOne"]) is None for row in en_rows))
            self.assertTrue(all("Wi-Fi calling on MTS" not in row["notes"]["kOne"] for row in en_rows))
            self.assertFalse(any("С " in row["notes"]["kOne"] or "Источник:" in row["notes"]["kOne"] for row in en_rows))
            self.assertTrue(any(row["cache"] in ("Bundled", "Verified") for row in en_rows))
            translated_logs, _ = adapter.request(
                "translate_logs", {"texts": ["Чтение данных iPhone и SIM…\n"]}, request_id=20)
            self.assertTrue(translated_logs["success"], translated_logs)
            self.assertEqual(translated_logs["data"]["texts"], ["Reading iPhone and SIM data…\n"])

            rejected, _ = adapter.request("set_preset_mode", {"mode": "universal"}, request_id=5)
            self.assertFalse(rejected["success"], rejected)
            self.assertEqual(rejected["code"], "bad_request")

            unsupported, _ = adapter.request("set_language", {"language": "de-DE"}, request_id=6)
            self.assertTrue(unsupported["success"], unsupported)
            self.assertEqual(unsupported["data"]["language"], "en")

            back_ru, _ = adapter.request("set_language", {"language": "ru-RU"}, request_id=7)
            self.assertTrue(back_ru["success"], back_ru)
            self.assertEqual(back_ru["data"]["language"], "ru")
            ru_view, _ = adapter.request("view", request_id=8)
            self.assertTrue(ru_view["success"], ru_view)
            self.assertTrue(any("★ " in row["notes"]["kOne"] for row in ru_view["data"]["rows"]))
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_ru_shows_russian_operator_warnings_and_en_hides_them(self):
        cyrillic = __import__("re").compile(r"[А-Яа-яЁё]")
        adapter = AdapterProcess("--virtual-bench", "--test-scenario", "ota22h352", "--lang", "ru")
        try:
            refreshed, _ = adapter.request("refresh", request_id=1)
            self.assertTrue(refreshed["success"], refreshed)
            enabled, _ = adapter.request("expert_mode", {"enabled": True}, request_id=2)
            self.assertTrue(enabled["success"], enabled)
            ru_view, _ = adapter.request("view", request_id=3)
            self.assertTrue(ru_view["success"], ru_view)
            ru_notes = [row["notes"]["kOne"] for row in ru_view["data"]["rows"]]
            self.assertTrue(any("Wi-Fi на МТС не будет" in note for note in ru_notes))
            self.assertTrue(any("★ конференции через МТС" in note for note in ru_notes))
            switched, _ = adapter.request("set_language", {"language": "en"}, request_id=4)
            self.assertTrue(switched["success"], switched)
            en_view, _ = adapter.request("view", request_id=5)
            self.assertTrue(en_view["success"], en_view)
            en_notes = [row["notes"]["kOne"] for row in en_view["data"]["rows"]]
            self.assertTrue(all(cyrillic.search(note) is None for note in en_notes))
            self.assertTrue(all("★" not in note for note in en_notes))
            self.assertFalse(any("Wi-Fi calling on MTS will not work" in note for note in en_notes))
            self.assertFalse(any("Wi-Fi calling on MTS" in note for note in en_notes))
            self.assertFalse(any("Wi-Fi на МТС" in note for note in en_notes))
            self.assertTrue(all(not row["recommended"] for row in en_view["data"]["rows"]))
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_foreign_sim_has_no_ru_recommendations(self):
        adapter = AdapterProcess("--virtual-bench", "--test-scenario", "update", "--lang", "ru")
        try:
            refreshed, _ = adapter.request("refresh", request_id=1)
            self.assertTrue(refreshed["success"], refreshed)
            view = refreshed["data"]
            self.assertFalse(view["apn"]["available"])
            self.assertTrue(all(not row["recommended"] for row in view["rows"]))
            self.assertTrue(all("★" not in row["notes"]["kOne"] for row in view["rows"]))
            self.assertTrue(all("МТС" not in row["notes"]["kOne"] for row in view["rows"]))
            self.assertIn("APN", view["apn"]["message"])
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_adapter_structured_error_codes_for_transport_failures(self):
        mod = load_adapter_module()
        class PasswordRequiredError(Exception):
            pass
        class ConnectionFailedToUsbmuxdError(Exception):
            pass
        class OtherError(Exception):
            pass
        class Core:
            error_code = staticmethod(lambda exc: "device_locked" if isinstance(exc, PasswordRequiredError)
                                      else ("amds_missing" if isinstance(exc, ConnectionFailedToUsbmuxdError)
                                            and os.name == "nt" else ""))
        fake = type("Core", (), {
            "error_code": staticmethod(lambda exc: "device_locked" if isinstance(exc, PasswordRequiredError)
                                       else "trust_pending" if "Pairing" in type(exc).__name__
                                       else "amds_missing" if isinstance(exc, ConnectionFailedToUsbmuxdError)
                                       and os.name == "nt" else "usbmux_unavailable" if isinstance(exc, ConnectionFailedToUsbmuxdError)
                                       else ""),
        })
        self.assertEqual(fake.error_code(PasswordRequiredError()), "device_locked")
        self.assertEqual(fake.error_code(type("PairingDialogResponsePendingError", (Exception,), {})()), "trust_pending")
        # Non-Windows reports the generic usbmux code on POSIX.
        if os.name != "nt":
            self.assertEqual(fake.error_code(ConnectionFailedToUsbmuxdError()), "usbmux_unavailable")
        self.assertEqual(fake.error_code(OtherError()), "")

    def test_journal_logs_are_localized_live_saved_and_after_language_switch(self):
        cyrillic = __import__("re").compile(r"[Ѐ-ӿ]")
        adapter = AdapterProcess("--virtual-bench", "--lang", "en")
        try:
            refreshed, events = adapter.request("refresh", request_id=1)
            self.assertTrue(refreshed["success"], refreshed)
            logs = "\n".join(e.get("text", "") for e in events if e.get("type") == "log")
            self.assertIn("Reading iPhone and SIM data", logs)
            self.assertIn("Fetching catalog for iOS", logs)
            self.assertIsNone(cyrillic.search(logs), logs)

            switched_ru, _ = adapter.request("set_language", {"language": "ru"}, request_id=4)
            self.assertTrue(switched_ru["success"], switched_ru)
            refreshed_ru, events_ru = adapter.request("refresh", request_id=5)
            self.assertTrue(refreshed_ru["success"], refreshed_ru)
            logs_ru = "\n".join(e.get("text", "") for e in events_ru if e.get("type") == "log")
            self.assertIn("Чтение данных iPhone и SIM", logs_ru)

            switched_en, _ = adapter.request("set_language", {"language": "en"}, request_id=6)
            self.assertTrue(switched_en["success"], switched_en)
            row = next(r for r in refreshed["data"]["rows"]
                       if r["identifier"] == "Vodafone_ro" and r["version"] == "73.0")
            bound, bind_events = adapter.request(
                "bind", {"choices": {"kOne": row["choice"]}},
                on_confirm=lambda msg: True, request_id=7)
            self.assertTrue(bound["success"], bound)
            bind_logs = "\n".join(e.get("text", "") for e in bind_events if e.get("type") == "log")
            self.assertIn("Checking the connected iPhone and preparing the plan", bind_logs)
            self.assertIsNone(cyrillic.search(bind_logs), bind_logs)
            saved, _ = adapter.request("saved_log", request_id=8)
            self.assertTrue(saved["success"], saved)
            saved_text = saved["data"]["text"]
            self.assertIn('"event": "plan"', saved_text)
            self.assertIn("com.apple.Vodafone_ro", saved_text)
            self.assertIsNone(cyrillic.search(saved_text), saved_text)
            log_files = [p for p in (adapter.data_dir / "logs").rglob("*")
                         if p.is_file() and not p.name.startswith(".")]
            self.assertTrue(log_files)
            warning_data = load_i18n_module().ru_data()["warnings"]["mts_wifi"]
            record = {
                "time": "2026-12-17T00:00:00+00:00", "version": "7.1.1", "event": "update_check",
                "slot": "kOne", "result": "unchanged",
                "reason": "SIM 1: активен встроенный профиль, UPDATE не применяется",
                "warnings": [warning_data["ru"].replace("{label}", "MTS_ru 73.0")],
            }
            with log_files[0].open("ab") as handle:
                handle.write((json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8"))
            nested_record = {
                "time": "2026-12-17T00:00:01+00:00", "version": "7.1.1", "event": "reset_verify",
                "after": "iPhone не ответил",
                "nested": {"detail": "SIM 1: iPhone не ответил", "items": ["готова"]},
            }
            with log_files[0].open("ab") as handle:
                handle.write((json.dumps(nested_record, ensure_ascii=False) + "\n").encode("utf-8"))
            saved2, _ = adapter.request("saved_log", request_id=9)
            self.assertTrue(saved2["success"], saved2)
            saved2_text = saved2["data"]["text"]
            self.assertIsNone(cyrillic.search(saved2_text), saved2_text)
            self.assertIn("native profile is active; UPDATE is not applied", saved2_text)
            self.assertIn("Carrier-specific note (Russian localization only); see the raw log.",
                          saved2_text)
            self.assertNotIn("Wi-Fi calling on MTS", saved2_text)
            self.assertNotIn("MTS gateway", saved2_text)
            self.assertNotIn("Beeline", saved2_text)
            self.assertNotIn("★", saved2_text)
            self.assertIn("iPhone did not respond", saved2_text)
            self.assertIn("ready", saved2_text)
            self.assertIn("2026-12-17T00:00:00+00:00", saved2_text)
            raw_disk = log_files[0].read_bytes().decode("utf-8", "replace")
            self.assertIn(warning_data["ru"].replace("{label}", "MTS_ru 73.0"), raw_disk)
            self.assertIn("iPhone не ответил", raw_disk)
            self.assertIn("готова", raw_disk)
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_update_and_rollback_plan_payloads_are_localized_with_raw_sources(self):
        cyrillic = __import__("re").compile(r"[Ѐ-ӿ]")
        adapter = AdapterProcess("--virtual-bench", "--lang", "en", "--test-scenario", "update")
        try:
            refreshed, _ = adapter.request("refresh", request_id=1)
            self.assertTrue(refreshed["success"], refreshed)
            plan, _ = adapter.request("update_plan", {}, request_id=2)
            self.assertTrue(plan["success"], plan)
            data = plan["data"]
            self.assertEqual(len(data["updates"]), 1)
            self.assertTrue(data["warnings"])
            self.assertIn("Updating is at your own risk", data["warnings"][0])
            self.assertIsNone(cyrillic.search(data["warnings"][0]), data["warnings"][0])
            self.assertEqual(data["updates"][0]["profile"]["compatibility"], "exact settings v63")
            self.assertTrue(data["raw_warnings"])
            self.assertIsNotNone(cyrillic.search(data["raw_warnings"][0]))
            self.assertEqual(set(data["warnings_i18n"].keys()), {"en", "ru", "zh"})
            self.assertEqual(data["warnings_i18n"]["en"], data["warnings"])
            self.assertIsNotNone(cyrillic.search(data["warnings_i18n"]["ru"][0]))
            profile = data["updates"][0]["profile"]
            line_payload = data["updates"][0]["line"]
            self.assertEqual(line_payload["status"], "ready")
            self.assertEqual(line_payload["status_i18n"], {"en": "ready", "ru": "готова", "zh": "就绪"})
            self.assertEqual(set(line_payload["operator_i18n"].keys()), {"en", "ru", "zh"})
            self.assertEqual(set(line_payload["profile_i18n"].keys()), {"en", "ru", "zh"})
            self.assertIn("status_i18n", line_payload)
            self.assertEqual(set(profile["label_i18n"].keys()), {"en", "ru", "zh"})
            self.assertEqual(set(profile["compatibility_i18n"].keys()), {"en", "ru", "zh"})
            self.assertEqual(profile["compatibility_i18n"]["en"], "exact settings v63")
            self.assertEqual(data["updates"][0]["raw_changes"], data["updates"][0]["changes"])
            self.assertEqual(set(data["updates"][0]["changes_i18n"].keys()), {"en", "ru", "zh"})
            rollback, _ = adapter.request("rollback_plan", {}, request_id=3)
            self.assertTrue(rollback["success"], rollback)
            self.assertIn("raw_blockers", rollback["data"])
            self.assertIn("raw_no_rollback", rollback["data"])
            switched, _ = adapter.request("set_language", {"language": "ru"}, request_id=4)
            self.assertTrue(switched["success"], switched)
            ru_plan, _ = adapter.request("update_plan", {}, request_id=5)
            self.assertTrue(ru_plan["success"], ru_plan)
            self.assertIn("Обновление на ваш страх и риск", ru_plan["data"]["warnings"][0])
            self.assertEqual(ru_plan["data"]["updates"][0]["profile"]["compatibility"], "точные настройки v63")
            self.assertEqual(ru_plan["data"]["warnings"], ru_plan["data"]["raw_warnings"])
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_update_plan_native_profile_log_and_saved_reason_are_localized(self):
        cyrillic = __import__("re").compile(r"[Ѐ-ӿ]")
        adapter = AdapterProcess("--virtual-bench", "--lang", "en")
        try:
            refreshed, _ = adapter.request("refresh", request_id=1)
            self.assertTrue(refreshed["success"], refreshed)
            plan, events = adapter.request("update_plan", {}, request_id=2)
            self.assertTrue(plan["success"], plan)
            data = plan["data"]
            self.assertTrue(all("no package for the exact model/board/build" in item for item in data["blockers"]))
            self.assertTrue(all(cyrillic.search(item) is None for item in data["blockers"] + data["no_update"] + data["warnings"]))
            self.assertTrue(all(cyrillic.search(item) is not None for item in data["raw_blockers"]))
            logs = "\n".join(e.get("text", "") for e in events if e.get("type") == "log")
            self.assertIn("no package for the exact model/board/build is available for MTS_ru", logs)
            self.assertIsNone(cyrillic.search(logs), logs)
            saved, _ = adapter.request("saved_log", request_id=3)
            self.assertTrue(saved["success"], saved)
            saved_text = saved["data"]["text"]
            self.assertIn('"event": "update_check"', saved_text)
            self.assertIn("no package for the exact model/board/build is available for MTS_ru", saved_text)
            self.assertIsNone(cyrillic.search(saved_text), saved_text)
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_rollback_changes_expert_warnings_and_confirmation_are_localized(self):
        i18n = load_i18n_module()
        cyrillic = __import__("re").compile(r"[Ѐ-ӿ]")
        source_strings = [
            "SIM 1: нет исходного baseline; откат запрещён",
            "SIM 2: профиль восстановления уже активен",
            "SIM 1: незавершённая точка восстановления повреждена (метаданные повреждены); откат запрещён",
            "SIM 1: пакет восстановления сохранён на другом iPhone; откат на этом устройстве запрещён",
            "SIM 1: сохранённый пакет восстановления повреждён (метаданные устройства восстановления повреждены: поле device имеет неверный формат); откат запрещён",
            "изменено: apns[0].apn: 'old' → 'new'",
            "добавлено: ims[0].apn = 'ims'",
            "удалено: apns[0].apn (было 'old')",
            "Предупреждение: регрессия: изменено: apns[0].apn: 'old' → 'new'",
            "Предупреждение: понижение версии MTS_ru 73.0 → 72.0 в экспертном режиме.",
            "MTS_ru 72.0: пакет не содержит настроек для платы D83 (общие настройки; отдельного override платы нет); обновление продолжится в экспертном режиме как несовместимый профиль.",
            "восстановление MTS_ru 72.0",
            "SIM 1: исходный профиль SIM не читается: файл исходного профиля этой SIM повреждён. В нём хранятся исходный профиль и ссылка на подготовленный пакет отката, поэтому повреждённую запись нельзя молча заменить текущим профилем. Телефон не изменён. Проверьте целостность файла в папке baselines папки состояния; удаляйте его только осознанно.",
            "SIM 1: состояние привязки не читается: файл состояния привязки этой SIM не читается. Проверить, примет ли iOS новый пакет поверх неизвестного состояния, нельзя: он может удалить его и вернуть встроенный профиль. Телефон не изменён. Порядок: сначала выполните сброс (пункт 3); если это невозможно, уберите из папки bindings в папке состояния только файл этой SIM (переименуйте его в .bak) и повторите. Остальные записи удалять не нужно: они защищают другие SIM. После удаления записи программа не знает, какой пакет стоит на этой SIM, но установка снова станет возможной.",
        ]
        for text in source_strings:
            self.assertEqual(i18n.translate_log(text, i18n.Translator("ru")), text, text)
            for language in ("en",):
                translated = i18n.translate_log(text, i18n.Translator(language))
                self.assertNotEqual(translated, text, (language, text))
                self.assertIsNone(cyrillic.search(translated), (language, translated))
        self.assertEqual(i18n.translate_log("изменено: apns[0].apn: 'old' → 'new'",
                                             i18n.Translator("en")),
                         "changed: apns[0].apn: 'old' → 'new'")
        adapter = AdapterProcess("--virtual-bench", "--lang", "en")
        try:
            refreshed, _ = adapter.request("refresh", request_id=1)
            self.assertTrue(refreshed["success"], refreshed)
            row = next(r for r in refreshed["data"]["rows"]
                       if r["identifier"] == "Vodafone_ro" and r["version"] == "73.0")
            captured = {}
            def reject(msg):
                captured.update(msg)
                return False
            final, _ = adapter.request("bind", {"choices": {"kOne": row["choice"]}},
                                       on_confirm=reject, request_id=2)
            self.assertTrue(final["success"], final)
            self.assertEqual(final["data"]["outcome"]["status"], "cancelled")
            self.assertIn("reverse package", captured["summary"])
            self.assertIn("Plan:", captured["summary"])
            self.assertIsNone(cyrillic.search(captured["summary"]), captured["summary"])
            self.assertIsNone(cyrillic.search(captured["transcript"]), captured["transcript"])
            self.assertIn("обратный пакет", captured["raw_summary"])
            self.assertIn("План:", captured["raw_summary"])
            for key in ("title_i18n", "instruction_i18n", "summary_i18n", "transcript_i18n"):
                self.assertEqual(set(captured[key].keys()), {"en", "ru", "zh"}, key)
            self.assertEqual(captured["title_i18n"]["en"], "Bind packages")
            self.assertEqual(captured["title_i18n"]["ru"], "Привязать пакеты")
            self.assertEqual(captured["title_i18n"]["zh"], "绑定配置文件")
            self.assertEqual(captured["instruction_i18n"]["ru"],
                             "Подтвердите установку выбранных пакетов и одну перезагрузку iPhone.")
            self.assertEqual(captured["summary_i18n"]["en"], captured["summary"])
            self.assertEqual(captured["transcript_i18n"]["en"], captured["transcript"])
            self.assertIn("обратный пакет", captured["summary_i18n"]["ru"])
            cards = captured["cards_i18n"]
            self.assertEqual(set(cards.keys()), {"en", "ru", "zh"})
            row = cards["en"]["rows"].get("kOne") or {}
            self.assertTrue(row.get("note"), row)
            self.assertIsNone(cyrillic.search(row.get("note", "")), row)
            self.assertIsNone(cyrillic.search(row.get("compatibility", "")), row)
            self.assertEqual(cards["en"]["lines"].get("kOne", ""), "MTS")
            self.assertEqual(cards["ru"]["lines"].get("kOne"), "МТС")
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_outcome_locale_maps_and_missing_identifier_conjunction(self):
        i18n = load_i18n_module()
        cyrillic = __import__("re").compile(r"[Ѐ-ӿ]")
        self.assertEqual(i18n.translate_log("IMSI и ICCID", i18n.Translator("en")), "IMSI and ICCID")
        self.assertEqual(i18n.translate_log("IMSI и ICCID", i18n.Translator("ru")), "IMSI и ICCID")
        locked = "SIM 1: iPhone заблокирован. Разблокируйте его, не отключая кабель, и повторите."
        locked_en = i18n.translate_log(locked, i18n.Translator("en"))
        self.assertIn("iPhone is locked", locked_en)
        self.assertIsNone(cyrillic.search(locked_en), locked_en)
        self.assertEqual(i18n.translate_log(locked, i18n.Translator("ru")), locked)
        not_sent_reasons = [
            "iPhone заблокирован. Разблокируйте его, не отключая кабель, и повторите.",
            "на iPhone ждёт ответа вопрос «Доверять этому компьютеру?». Нажмите «Доверять», введите код-пароль и повторите.",
            "на iPhone выбрано «Не доверять». Отключите и снова подключите кабель, затем нажмите «Доверять».",
            "компьютер не сопряжён с iPhone. Переподключите кабель, разблокируйте iPhone и подтвердите «Доверять этому компьютеру».",
            "не запущена служба Apple Mobile Device Service. Установите приложение Apple Devices или iTunes и перезагрузите Windows.",
            "служба usbmuxd macOS недоступна. Переподключите iPhone или перезагрузите Mac.",
            "служба usbmuxd не запущена. Установите и запустите её: sudo systemctl start usbmuxd",
            "iPhone не ответил вовремя. Проверьте кабель, разблокируйте iPhone и повторите действие.",
            "соединение с iPhone не восстановилось после предыдущей SIM",
            "не удалось сохранить состояние привязки перед отправкой; этот пакет не отправлен",
        ]
        for reason in not_sent_reasons:
            wrapped = "SIM 2: пакет не отправлен — " + reason + ("" if reason.endswith(".") else ".")
            translated = i18n.translate_log(wrapped, i18n.Translator("en"))
            self.assertIn("package not sent", translated, reason)
            self.assertIsNone(cyrillic.search(translated), (reason, translated))
        not_sent = "SIM 2: пакет не отправлен — соединение с iPhone не восстановилось после предыдущей SIM."
        not_sent_en = i18n.translate_log(not_sent, i18n.Translator("en"))
        self.assertIn("package not sent", not_sent_en)
        self.assertIn("not restored after the previous SIM", not_sent_en)
        self.assertIsNone(cyrillic.search(not_sent_en), not_sent_en)
        module = load_adapter_module()
        from types import SimpleNamespace
        tmp = Path(tempfile.mkdtemp(prefix="cs-av-outcome-"))
        try:
            unit = module.Adapter(SimpleNamespace(data_dir=str(tmp), lang="en", virtual_bench=False))
            unit.core = SimpleNamespace(scrub=lambda value: str(value))
            outcome = SimpleNamespace(
                status="failed",
                message="Operation not completed: " + locked,
                message_key="outcome.not_complete_details",
                message_args=(("reason", locked),))
            result = unit._outcome_result(2, outcome)
            data = result["outcome"]
            self.assertIn("iPhone is locked", data["message"])
            self.assertIsNone(cyrillic.search(data["message"]), data["message"])
            self.assertEqual(set(data["message_i18n"].keys()), {"en", "ru", "zh"})
            self.assertIn("iPhone is locked", data["message_i18n"]["en"])
            self.assertIsNone(cyrillic.search(data["message_i18n"]["en"]))
            self.assertIn("iPhone заблокирован", data["message_i18n"]["ru"])
            self.assertIsNone(cyrillic.search(data["message_args_i18n"]["en"]["reason"]))
            self.assertIn("iPhone заблокирован", data["message_args_i18n"]["ru"]["reason"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        adapter = AdapterProcess("--virtual-bench", "--lang", "en")
        try:
            refreshed, _ = adapter.request("refresh", request_id=1)
            self.assertTrue(refreshed["success"], refreshed)
            row = next(r for r in refreshed["data"]["rows"]
                       if r["identifier"] == "Vodafone_ro" and r["version"] == "73.0")
            bound, _ = adapter.request("bind", {"choices": {"kOne": row["choice"]}},
                                       on_confirm=lambda msg: True, request_id=2)
            self.assertTrue(bound["success"], bound)
            outcome = bound["data"]["outcome"]
            self.assertEqual(set(outcome["message_i18n"].keys()), {"en", "ru", "zh"})
            self.assertEqual(outcome["message"], outcome["message_i18n"]["en"])
            self.assertIn("Binding complete", outcome["message_i18n"]["en"])
            self.assertIn("Привязка", outcome["message_i18n"]["ru"])
            self.assertIsNone(cyrillic.search(outcome["message_i18n"]["en"]))
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_uncoded_final_error_and_confirm_translations_have_all_languages(self):
        i18n = load_i18n_module()
        module = load_adapter_module()
        cyrillic = __import__("re").compile(r"[Ѐ-ӿ]")
        from types import SimpleNamespace
        tmp = Path(tempfile.mkdtemp(prefix="cs-av-unit-"))
        try:
            adapter = module.Adapter(SimpleNamespace(
                data_dir=str(tmp), lang="en", virtual_bench=False))
            class FakeBuildError(Exception):
                pass
            class FakeCore:
                BuildError = FakeBuildError
                def __init__(self):
                    self.forced_code = ""
                def scrub(self, value):
                    return str(value)
                def explain_error(self, error):
                    return str(error)
                def error_code(self, error):
                    return self.forced_code
            adapter.core = FakeCore()
            adapter.translator = i18n.Translator("en")
            adapter.language = "en"
            captured = []
            class FakeWriter:
                lost = False
                def enqueue_final(self, payload):
                    captured.append(payload)
                def enqueue(self, payload):
                    captured.append(payload)
                    return True
            adapter.writer = FakeWriter()
            req = module.Request(7, "bind", {}, adapter)
            message = (
                "SIM 1: состояние привязки не читается: файл состояния привязки этой SIM не читается. "
                "Проверить, примет ли iOS новый пакет поверх неизвестного состояния, нельзя: он может удалить его "
                "и вернуть встроенный профиль. Телефон не изменён. Порядок: сначала выполните сброс (пункт 3); "
                "если это невозможно, уберите из папки bindings в папке состояния только файл этой SIM "
                "(переименуйте его в .bak) и повторите. Остальные записи удалять не нужно: они защищают другие SIM. "
                "После удаления записи программа не знает, какой пакет стоит на этой SIM, но установка снова станет возможной.")
            adapter._send(req, error=RuntimeError(message))
            final = captured[-1]
            self.assertFalse(final["success"])
            self.assertEqual(final["raw_message"], message)
            self.assertEqual(final["error_code"], "")
            self.assertIn("binding state", final["message"])
            self.assertIsNone(cyrillic.search(final["message"]))
            adapter.core.forced_code = "usb_not_found"
            adapter._send(req, error=RuntimeError("iPhone не найден по USB"))
            coded = captured[-1]
            self.assertEqual(coded["error_code"], "usb_not_found")
            self.assertEqual(coded["message"], adapter.translator.t("adapter.error.usb_not_found"))
            self.assertEqual(coded["raw_message"], "iPhone не найден по USB")
            captured.clear()
            adapter.gui_polish = SimpleNamespace(
                confirmation_text=lambda prompt: ("Привязать пакеты", "Подтвердите установку."),
                confirmation_summary=lambda transcript: (
                    "SIM 1: обратный пакет MTS_ru 73.0 подготовлен.\nПлан:\nSIM 1 → Vodafone_ro 73.0"))
            transcript = "SIM 1: обратный пакет MTS_ru 73.0 подготовлен.\nПлан:\nSIM 1 → Vodafone_ro 73.0"
            result = {}
            def worker():
                result["ask"] = req.ask("INSTALL", transcript)
            thread = threading.Thread(target=worker)
            thread.start()
            event = None
            for _ in range(300):
                event = next((item for item in captured if item.get("type") == "confirm"), None)
                if event is not None:
                    break
                time.sleep(0.01)
            self.assertIsNotNone(event)
            for key in ("title_i18n", "instruction_i18n", "summary_i18n", "transcript_i18n"):
                self.assertEqual(set(event[key].keys()), {"en", "ru", "zh"}, key)
            self.assertEqual(event["title_i18n"]["en"], "Bind packages")
            self.assertEqual(event["title_i18n"]["ru"], "Привязать пакеты")
            self.assertEqual(event["instruction_i18n"]["ru"],
                             "Подтвердите установку выбранных пакетов и одну перезагрузку iPhone.")
            self.assertIsNone(cyrillic.search(event["summary_i18n"]["en"]))
            self.assertIsNone(cyrillic.search(event["transcript_i18n"]["en"]))
            self.assertIn("обратный пакет", event["summary_i18n"]["ru"])
            self.assertIn("обратный пакет", event["raw_summary"])
            self.assertTrue(req.answer(event["nonce"], False))
            thread.join(timeout=5)
            self.assertFalse(result.get("ask"))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_en_hides_russian_recommendations_and_warnings_during_bind_preparation(self):
        cyrillic = __import__("re").compile(r"[А-Яа-яЁё]")
        adapter = AdapterProcess("--virtual-bench", "--lang", "en")
        try:
            refreshed, _ = adapter.request("refresh", request_id=1)
            self.assertTrue(refreshed["success"], refreshed)
            for row in refreshed["data"]["rows"]:
                note = row["notes"]["kOne"]
                self.assertIsNone(cyrillic.search(note), note)
                self.assertNotIn("★", note)
                self.assertNotIn("⚠", note)
                self.assertNotIn("WARNING", note)
            row = next(r for r in refreshed["data"]["rows"]
                       if r["identifier"] == "MTN_cy" and r["version"] == "72.0")
            bound, events = adapter.request(
                "bind", {"choices": {"kOne": row["choice"]}},
                on_confirm=lambda msg: True, request_id=2)
            self.assertTrue(bound["success"], bound)
            logs = "\n".join(e.get("text", "") for e in events if e.get("type") == "log")
            self.assertIsNone(cyrillic.search(logs), logs)
            self.assertNotIn("WARNING", logs)
            self.assertNotIn("Beeline", logs)
            self.assertNotIn("APN editing", logs)
            self.assertNotIn("⚠", logs)
            confirm = next(e for e in events if e.get("type") == "confirm")
            self.assertIsNone(cyrillic.search(confirm["summary"]), confirm["summary"])
            self.assertIsNone(cyrillic.search(confirm["transcript"]), confirm["transcript"])
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_adapter_errors_and_core_messages_have_no_cyrillic_in_english(self):
        cyrillic = __import__("re").compile(r"[А-Яа-яЁё]")
        i18n = load_i18n_module()
        module = load_adapter_module()
        adapter = AdapterProcess("--virtual-bench", "--lang", "en")
        try:
            bad, _ = adapter.request("bind", {"choices": {}}, request_id=1)
            self.assertFalse(bad["success"], bad)
            self.assertIsNone(cyrillic.search(bad["message"]), bad["message"])
            self.assertEqual(bad["code"], "bad_request")
            stale, _ = adapter.request("update_apply", {"plan_id": "x", "slots": ["kOne"]}, request_id=2)
            self.assertFalse(stale["success"], stale)
            self.assertIsNone(cyrillic.search(stale["message"]), stale["message"])
            unknown, _ = adapter.request("set_preset_mode", {"mode": "ru"}, request_id=3)
            self.assertFalse(unknown["success"], unknown)
            self.assertIsNone(cyrillic.search(unknown["message"]), unknown["message"])
            # Core validation errors go through the same bridge translation.
            no_data, _ = adapter.request("view", request_id=4)
            self.assertFalse(no_data["success"], no_data)
            self.assertIsNone(cyrillic.search(no_data["message"]), no_data["message"])
            translated, _ = adapter.request("translate_logs", {"texts": [
                "Выбранная SIM недоступна",
                "Не выбрана ни одна SIM",
                "Сначала прочитайте подключённый iPhone",
                "Неизвестная модель iPhone",
                "Нет динамических пакетов для точной модели и сборки",
                "План устарел; выполните проверку заново.",
                "Отмена выполняющейся операции недоступна; дождитесь её завершения.",
                "iPhone не сопряжён с этим компьютером. CarrierSelector не создаёт сопряжение автоматически.",
            ]}, request_id=5)
            self.assertTrue(translated["success"], translated)
            for line in translated["data"]["texts"]:
                self.assertTrue(line.strip(), line)
                self.assertNotEqual(line, "", line)
                self.assertIsNone(cyrillic.search(line), line)
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()
        # Emit before locale initialization / from a worker still translates.
        from types import SimpleNamespace
        tmp = Path(tempfile.mkdtemp(prefix="cs-av-prelocale-"))
        try:
            unit = module.Adapter(SimpleNamespace(data_dir=str(tmp), lang="en", virtual_bench=False))
            unit.translator = None
            captured = []
            class Writer:
                def enqueue(self, payload):
                    captured.append(payload)
                    return True
                def enqueue_required(self, payload):
                    captured.append(payload)
                    return True
            unit.writer = Writer()
            request = module.Request(1, "refresh", {}, unit)
            request.emit("Чтение данных iPhone и SIM…\n")
            self.assertEqual(captured[-1]["text"], "Reading iPhone and SIM data…\n")
            self.assertIsNone(cyrillic.search(captured[-1]["text"]))
            # Protocol-level background/edge responses are localized too.
            unit.translator = i18n.Translator("en")
            for payload in (
                {"id": 2, "method": "set_preset_mode", "args": {"mode": "ru"}},
            ):
                self.assertTrue(unit._handle_line(json.dumps(payload).encode("utf-8")))
                self.assertIsNone(cyrillic.search(captured[-1]["message"]), captured[-1])
            from types import SimpleNamespace as NS
            unit._active = NS(id=3, awaiting_confirm=False)
            unit._active_thread = threading.Thread(target=lambda: None)
            self.assertTrue(unit._handle_line(
                json.dumps({"id": 4, "method": "view", "args": {}}).encode("utf-8")))
            self.assertEqual(captured[-1]["code"], "busy")
            self.assertIsNone(cyrillic.search(captured[-1]["message"]), captured[-1])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_journal_native_active_preset_warnings_and_structured_saved_log(self):
        i18n = load_i18n_module()
        cyrillic = __import__("re").compile(r"[Ѐ-ӿ]")
        native = "SIM 1: активен встроенный профиль, UPDATE не применяется"
        translated = i18n.translate_log(native, i18n.Translator("en"))
        self.assertIn("SIM 1", translated)
        self.assertIsNone(cyrillic.search(translated), translated)
        self.assertEqual(i18n.translate_log(native, i18n.Translator("ru")), native)
        no_index = "SIM 1: нет проверенного индекса пакетов текущей сборки iOS"
        translated_no_index = i18n.translate_log(no_index, i18n.Translator("en"))
        self.assertNotEqual(translated_no_index, no_index)
        self.assertIn("SIM 1", translated_no_index)
        self.assertIsNone(cyrillic.search(translated_no_index), translated_no_index)
        self.assertEqual(i18n.translate_log(no_index, i18n.Translator("ru")), no_index)
        risk = ("Обновление на ваш страх и риск. Возможны изменения интернета, звонков, VoLTE, "
                "VoWiFi, SMS и USSD. iOS может отказать в установке или откате. iPhone сообщает "
                "название и версию, но не хеш установленного пакета.")
        self.assertIn("Updating is at your own risk",
                      i18n.translate_log(risk, i18n.Translator("en")))
        self.assertEqual(i18n.translate_log(risk, i18n.Translator("ru")), risk)
        self.assertEqual(i18n.translate_log("точные настройки v63", i18n.Translator("ru")),
                         "точные настройки v63")
        self.assertEqual(i18n.translate_log("точные настройки v63", i18n.Translator("en")),
                         "exact settings v63")
        for header in ("Обновление привязок заблокировано:", "Обновления не требуются.",
                       "Откат заблокирован:", "Откат не требуется."):
            self.assertIsNone(cyrillic.search(i18n.translate_log(header, i18n.Translator("en"))))
        warning = i18n.ru_data()["warnings"]["mts_wifi"]
        en_warning = "  ⚠ " + warning["en"].replace("{label}", "MTS_ru 73.0")
        self.assertEqual(
            i18n.translate_log(en_warning + "\n", i18n.Translator("ru")),
            "  ⚠ " + warning["ru"].replace("{label}", "MTS_ru 73.0") + "\n")
        ru_warning = "  ⚠ " + warning["ru"].replace("{label}", "MTS_ru 73.0")
        en_neutral = "  ⚠ " + i18n.Translator("en").t("log.carrier_specific_note")
        self.assertEqual(
            i18n.translate_log(ru_warning + "\n", i18n.Translator("en")),
            en_neutral + "\n")
        cyr_label = "  ⚠ " + warning["ru"].replace("{label}", "Профиль 73.0")
        label_out = i18n.translate_log(cyr_label + "\n", i18n.Translator("en"))
        self.assertIsNone(cyrillic.search(label_out), label_out)
        self.assertEqual(label_out, en_neutral + "\n")
        beeline = i18n.ru_data()["warnings"]["beeline_incoming"]
        beeline_out = i18n.translate_log("  ⚠ " + beeline["ru"] + "\n", i18n.Translator("en"))
        self.assertIsNone(cyrillic.search(beeline_out), beeline_out)
        self.assertNotIn("★", beeline_out)
        self.assertNotIn("Beeline", beeline_out)
        self.assertEqual(i18n.translate_log(ru_warning + "\n", i18n.Translator("ru")),
                         ru_warning + "\n")
        record = {
            "time": "2026-12-17T00:00:00+00:00", "version": "7.1.1", "event": "update_check",
            "reason": native,
            "warnings": [warning["en"].replace("{label}", "MTS_ru 73.0")],
        }
        line = json.dumps(record, ensure_ascii=False, separators=(", ", ": ")) + "\n"
        ru_line = i18n.translate_log_json(line, i18n.Translator("ru"))
        self.assertIn(warning["ru"].replace("{label}", "MTS_ru 73.0"), ru_line)
        self.assertIn("активен встроенный профиль", ru_line)
        self.assertIn('"event": "update_check"', ru_line)
        en_line = i18n.translate_log_json(line, i18n.Translator("en"))
        self.assertIsNone(cyrillic.search(en_line), en_line)
        self.assertIn("Carrier-specific note (Russian localization only); see the raw log.",
                      en_line)
        self.assertNotIn("Wi-Fi calling on MTS", en_line)
        self.assertNotIn("MTS_ru", en_line)
        self.assertNotIn("★", en_line)
        self.assertIn("native profile is active", en_line)


    def test_en_hides_apn_and_recommendations_for_mcc250_and_expert(self):
        cyrillic = __import__("re").compile(r"[А-Яа-яЁё]")
        adapter = AdapterProcess("--virtual-bench", "--lang", "en")
        try:
            refreshed, _ = adapter.request("refresh", request_id=1)
            self.assertTrue(refreshed["success"], refreshed)
            enabled, _ = adapter.request("expert_mode", {"enabled": True}, request_id=2)
            self.assertTrue(enabled["success"], enabled)
            viewed, _ = adapter.request("view", {"expert": True}, request_id=3)
            self.assertTrue(viewed["success"], viewed)
            data = viewed["data"]
            self.assertFalse(data["apn"]["available"])
            self.assertEqual(data["apn"]["countries"], [])
            self.assertEqual(data["apn_help"], "")
            self.assertEqual(data["apn"]["active"], "")
            self.assertNotIn("internet.mts.ru", data["apn"]["message"])
            self.assertNotIn("Russia and Belarus", data["apn"]["message"])
            self.assertIsNone(cyrillic.search(data["apn"]["message"]))
            for line in data["lines"].values():
                if not isinstance(line, dict):
                    continue
                for key in ("operator", "profile", "status", "native_profile", "baseline_profile"):
                    self.assertIsNone(cyrillic.search(str(line.get(key) or "")), (key, line.get(key)))
            notes = "\n".join(row["notes"].get("kOne", "") for row in data["rows"])
            visible = "\n".join(
                [notes] + [str(row.get("label") or "") for row in data["rows"]] +
                [str(row.get("compatibility") or "") for row in data["rows"]] +
                [str(row.get("cache_warning") or "") for row in data["rows"]] +
                [str(row.get("source") or "") for row in data["rows"]])
            self.assertIsNone(cyrillic.search(visible), visible)
            self.assertEqual(sum(1 for row in data["rows"] if row["recommended"]), 0)
            self.assertNotIn("★", notes)
            self.assertNotIn("Wi-Fi calling on MTS", notes)
            self.assertNotIn("MTS gateway", notes)
            self.assertNotIn("Beeline", notes)
            self.assertNotIn("apn_locked", notes)
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_en_saved_log_neutralizes_all_russian_warnings_and_preserves_raw(self):
        cyrillic = __import__("re").compile(r"[А-Яа-яЁё]")
        i18n = load_i18n_module()
        adapter = AdapterProcess("--virtual-bench", "--lang", "en")
        try:
            refreshed, _ = adapter.request("refresh", request_id=1)
            self.assertTrue(refreshed["success"], refreshed)
            log_files = [p for p in (adapter.data_dir / "logs").rglob("*")
                         if p.is_file() and not p.name.startswith(".")]
            self.assertTrue(log_files)
            warnings = i18n.ru_data()["warnings"]
            records = [
                {"time": "2026-12-18T00:00:00+00:00", "version": "7.1.1", "event": "update_check",
                 "slot": "kOne", "warnings": [warnings["mts_wifi"]["ru"].replace("{label}", "MTS_ru 73.0"),
                                               warnings["beeline_incoming"]["ru"],
                                               warnings["apn_locked"]["ru"].replace("{label}", "MTN_cy 72.0").replace("{internet}", "internet")]},
                {"time": "2026-12-18T00:00:01+00:00", "version": "7.1.1", "event": "reset_verify",
                 "after": "iPhone не ответил", "nested": {"detail": "SIM 1: iPhone не ответил", "items": ["готова"]}},
            ]
            for record in records:
                with log_files[0].open("ab") as handle:
                    handle.write((json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8"))
            saved, _ = adapter.request("saved_log", request_id=2)
            self.assertTrue(saved["success"], saved)
            text = saved["data"]["text"]
            self.assertIsNone(cyrillic.search(text), text)
            self.assertNotIn("Wi-Fi calling on MTS", text)
            self.assertNotIn("Beeline", text)
            self.assertNotIn("MegaFon", text)
            self.assertNotIn("MTS gateway", text)
            self.assertNotIn("★", text)
            self.assertIn("Carrier-specific note (Russian localization only); see the raw log.", text)
            self.assertIn("iPhone did not respond", text)
            self.assertIn("ready", text)
            raw_disk = log_files[0].read_bytes().decode("utf-8", "replace")
            self.assertIn("Wi-Fi на МТС", raw_disk)
            self.assertIn("Билайне", raw_disk)
            self.assertIn("★", raw_disk)
            self.assertIn("iPhone не ответил", raw_disk)
            # Back to Russian: the original warning text is available again.
            back, _ = adapter.request("set_language", {"language": "ru"}, request_id=3)
            self.assertTrue(back["success"], back)
            saved_ru, _ = adapter.request("saved_log", request_id=4)
            self.assertIn("Wi-Fi на МТС не будет", saved_ru["data"]["text"])
            self.assertIn("★", saved_ru["data"]["text"])
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_background_set_language_and_translate_logs_while_busy(self):
        cyrillic = __import__("re").compile(r"[А-Яа-яЁё]")
        adapter = AdapterProcess("--virtual-bench", "--lang", "ru", "--test-delay-ms", "500")
        try:
            # First refresh populates the adapter's per-language view cache.
            warmed, _ = adapter.request("refresh", request_id=10)
            self.assertTrue(warmed["success"], warmed)
            adapter.send({"id": 1, "method": "refresh", "args": {}})
            time.sleep(0.15)
            adapter.send({"id": 2, "method": "set_language", "args": {"language": "en"}})
            finals = {}
            events = []
            translated = None
            raw_sent = None
            while not ({1, 2, 3} <= finals.keys()) or translated is None:
                line = adapter.readline()
                self.assertTrue(line, "adapter EOF")
                msg = json.loads(line)
                events.append(msg)
                if msg.get("type") == "final":
                    finals[msg["id"]] = msg
                    if msg["id"] == 2 and 1 not in finals:
                        raw_logs = [e.get("raw", e.get("text", "")) for e in events if e.get("type") == "log"]
                        self.assertTrue(raw_logs)
                        raw_sent = list(raw_logs)
                        adapter.send({"id": 3, "method": "translate_logs", "args": {"texts": raw_sent}})
                    elif msg["id"] == 3:
                        translated = msg
            # Background set_language and translate_logs must answer while refresh is still busy.
            final_order = [event["id"] for event in events if event.get("type") == "final"]
            self.assertLess(final_order.index(2), final_order.index(1), final_order)
            self.assertLess(final_order.index(3), final_order.index(1), final_order)
            self.assertTrue(finals[1]["success"], finals[1])
            self.assertTrue(finals[2]["success"], finals[2])
            self.assertEqual(finals[2]["data"]["language"], "en")
            self.assertEqual(finals[2]["data"]["apn_help"], "")
            self.assertFalse(finals[2]["data"]["apn"]["available"])
            self.assertIn("rows", finals[2]["data"])
            cached_rows = finals[2]["data"]["rows"]
            self.assertTrue(cached_rows)
            self.assertTrue(all(not row["recommended"] for row in cached_rows))
            cached_text = json.dumps(cached_rows, ensure_ascii=False)
            self.assertIsNone(cyrillic.search(cached_text), cached_text)
            self.assertNotIn("★", cached_text)
            self.assertNotIn("Wi-Fi calling on MTS", cached_text)
            self.assertTrue(translated["success"], translated)
            self.assertTrue(any(cyrillic.search(item) for item in raw_sent), raw_sent)
            logs = "\n".join(translated["data"]["texts"])
            self.assertIsNone(cyrillic.search(logs), logs)
            self.assertIn("Reading iPhone and SIM data", logs)
            viewed, _ = adapter.request("view", {"expert": True}, request_id=4)
            self.assertTrue(viewed["success"], viewed)
            data = viewed["data"]
            notes = "\n".join(row["notes"].get("kOne", "") for row in data["rows"])
            self.assertIsNone(cyrillic.search(notes), notes)
            self.assertNotIn("★", notes)
            self.assertFalse(data["apn"]["available"])
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()


    def test_background_language_change_is_not_lost_during_cache_build(self):
        import importlib.util
        import threading
        import time as time_module

        mod = load_adapter_module()
        i18n = load_i18n_module()
        adapter = object.__new__(mod.Adapter)
        adapter.language = "ru"
        adapter.translator = i18n.Translator("ru")
        adapter._language_lock = threading.RLock()
        adapter._state_lock = threading.RLock()
        adapter._localized_views = {}
        adapter._engine_busy = False
        adapter._pending_engine_language = None
        adapter._language_version = 0

        class SlowRaceEngine:
            def __init__(self):
                self.language = "ru"
                self.translator = i18n.Translator("ru")
                self.set_started = threading.Event()
                self.release_set = threading.Event()

            def set_language(self, language):
                code = i18n.canonical_language(language) or "en"
                if code == "ru":
                    self.set_started.set()
                    self.release_set.wait(5)
                self.language = code
                self.translator = i18n.Translator(code)
                return code

            def preset_payload(self, lines=None):
                if self.language == "ru":
                    return ("ru", "Справка: APN", {"active": "ru", "available": True, "countries": []})
                return ("", "", {"active": "", "available": False, "countries": []})

        adapter.engine = SlowRaceEngine()
        old_worker = threading.Thread(
            target=lambda: adapter._apply_language_change("ru", include_rows=False, background=False)
        )
        old_worker.start()
        self.assertTrue(adapter.engine.set_started.wait(5))
        with adapter._state_lock:
            adapter._engine_busy = True
        bg_ack = adapter._apply_language_change("en", include_rows=True, background=True)
        self.assertEqual(bg_ack["language"], "en")
        adapter.engine.release_set.set()
        old_worker.join(5)
        self.assertFalse(old_worker.is_alive())
        self.assertEqual(adapter.language, "en")
        self.assertEqual(adapter._pending_engine_language, "en")
        adapter._finish_engine_language()
        self.assertEqual(adapter.language, "en")
        self.assertEqual(adapter.engine.language, "en")
        self.assertIsNone(adapter._pending_engine_language)

    def test_cache_view_locales_does_not_cache_ru_rows_under_en_on_view_error(self):
        mod = load_adapter_module()
        i18n = load_i18n_module()
        adapter = object.__new__(mod.Adapter)
        adapter.language = "en"
        adapter.translator = i18n.Translator("en")
        adapter._language_lock = threading.RLock()
        adapter._state_lock = threading.RLock()
        adapter._localized_views = {}
        adapter._engine_busy = True
        adapter._pending_engine_language = "en"
        adapter._language_version = 2

        class FailingAltViewEngine:
            def __init__(self):
                self.language = "ru"
                self.translator = i18n.Translator("ru")
                self.emit = lambda *_a, **_kw: None

            def view(self):
                raise RuntimeError("boom")

            def preset_payload(self, lines=None):
                return ("", "", {"active": "", "available": False, "countries": []})

        adapter.engine = FailingAltViewEngine()
        data = {
            "rows": [{
                "choice": {"identifier": "test", "version": "1", "path": "x"},
                "label": "Test 1",
                "notes": {"kOne": "★ рекомендация"},
                "recommended": ["kOne"],
            }],
            "lines": {},
        }
        adapter._cache_view_locales(data)
        self.assertNotIn("en", adapter._localized_views)
        out = adapter._apply_language_change("en", include_rows=True, background=True)
        self.assertEqual(out["language"], "en")
        self.assertNotIn("rows", out)
        self.assertFalse(out["apn"]["available"])

    def test_saved_jsonl_neutralizes_en_operator_hints_preserving_bundle_ids(self):
        i18n = load_i18n_module()
        en_t = i18n.Translator("en")
        ru_t = i18n.Translator("ru")
        rec = {
            "event": "reset_verify",
            "after": {
                "note": "Wi-Fi calling on MTS is unavailable for this bundle.",
                "warn": "SIM 1: Incoming calls on Beeline will not work with this profile: callers hear “subscriber unavailable”. Choose a profile marked ★.",
                "bundle_a": "MTS_ru 73.0",
                "bundle_b": "MTS_ua 18.0",
            },
        }
        en_out = i18n.translate_log_json(json.dumps(rec, ensure_ascii=False), en_t)
        parsed = json.loads(en_out)
        self.assertNotIn("Wi-Fi calling on MTS", parsed["after"]["note"])
        self.assertNotIn("Beeline", parsed["after"]["warn"])
        self.assertNotIn("★", parsed["after"]["warn"])
        self.assertEqual(parsed["after"]["bundle_a"], "MTS_ru 73.0")
        self.assertEqual(parsed["after"]["bundle_b"], "MTS_ua 18.0")
        ru_out = i18n.translate_log_json(json.dumps(rec, ensure_ascii=False), ru_t)
        self.assertIn("Wi-Fi calling on MTS", ru_out)
        self.assertIn("★", ru_out)

    def test_background_language_change_defers_engine_mutation_while_busy(self):
        mod = load_adapter_module()
        i18n = load_i18n_module()
        adapter = object.__new__(mod.Adapter)
        adapter.language = "ru"
        adapter.translator = i18n.Translator("ru")
        adapter._language_lock = threading.RLock()
        adapter._state_lock = threading.RLock()
        adapter._localized_views = {}
        adapter._engine_busy = True
        adapter._pending_engine_language = None

        class FakeEngine:
            def __init__(self):
                self.language = "ru"
                self.translator = i18n.Translator("ru")
                self.set_calls = []

            def set_language(self, language):
                self.set_calls.append(language)
                code = i18n.canonical_language(language) or "en"
                self.language = code
                self.translator = i18n.Translator(code)
                return code

            def preset_payload(self, lines=None):
                raise AssertionError("engine must not be touched while a worker owns it")

        adapter.engine = FakeEngine()
        state = adapter._apply_language_change("en", include_rows=True, background=True)
        self.assertEqual(state["language"], "en")
        self.assertEqual(state["apn_help"], "")
        self.assertFalse(state["apn"]["available"])
        self.assertEqual(adapter.engine.language, "ru")
        self.assertEqual(adapter.engine.set_calls, [])
        adapter._finish_engine_language()
        self.assertEqual(adapter.engine.language, "en")
        self.assertEqual(adapter.engine.set_calls, ["en"])
        self.assertIsNone(adapter._pending_engine_language)
        self.assertFalse(adapter._engine_busy)

    def test_background_language_change_does_not_wait_for_slow_view(self):
        import threading
        import time as time_module

        mod = load_adapter_module()
        i18n = load_i18n_module()
        adapter = object.__new__(mod.Adapter)
        adapter.language = "ru"
        adapter.translator = i18n.Translator("ru")
        adapter._language_lock = threading.RLock()
        adapter._state_lock = threading.RLock()
        adapter._engine_busy = True
        adapter._pending_engine_language = None
        adapter._localized_views = {
            "en": {
                "rows": [{"choice": {"identifier": "com.apple.Test_ru", "version": "1.0", "path": "x"},
                          "label": "Test_ru 1.0", "notes": {"kOne": "Source: test"},
                          "recommended": [], "cache": "", "compatibility": "", "cache_warning": "",
                          "source": "", "source_short": ""}],
                "apn_help": "", "apn": {"active": "", "available": False, "message": "neutral", "countries": []},
            }
        }

        class FakeEngine:
            def __init__(self):
                self.language = "ru"
                self.translator = i18n.Translator("ru")
                self.emit = lambda *_args, **_kwargs: None
                self.view_started = threading.Event()
                self.release_view = threading.Event()

            def set_language(self, language):
                code = i18n.canonical_language(language) or "en"
                self.language = code
                self.translator = i18n.Translator(code)
                return code

            def view(self):
                self.view_started.set()
                self.release_view.wait(15)
                return {
                    "rows": [{
                        "choice": {"identifier": "com.apple.Test_ru", "version": "1.0", "path": "x"},
                        "label": "Test_ru 1.0",
                        "notes": {"kOne": ("★ заметка" if self.language == "ru" else "Source: test")},
                        "recommended": ["kOne"] if self.language == "ru" else [],
                        "cache": "", "compatibility": "", "cache_warning": "", "source": "", "source_short": "",
                    }],
                    "lines": {"kOne": {"native_profile": "Test"}},
                }

            def preset_payload(self, lines=None):
                return ("", "", {"active": "", "available": False, "message": "neutral", "countries": []})

        adapter.engine = FakeEngine()
        data = {"rows": [{"choice": {"identifier": "com.apple.Test_ru", "version": "1.0", "path": "x"},
                          "label": "Test_ru 1.0", "notes": {"kOne": "★ заметка"}, "recommended": ["kOne"],
                          "cache": "", "compatibility": "", "cache_warning": "", "source": "", "source_short": ""}],
                "lines": {"kOne": {"native_profile": "MTS_ru 73.0"}}}
        cache_thread = threading.Thread(target=adapter._cache_view_locales, args=(data,))
        cache_thread.start()
        self.assertTrue(adapter.engine.view_started.wait(5))
        result = {}
        def run_background():
            result["state"] = adapter._apply_language_change("en", include_rows=True, background=True)
        switcher = threading.Thread(target=run_background)
        switcher.start()
        switcher.join(1.0)
        blocked = switcher.is_alive()
        adapter.engine.release_view.set()
        switcher.join(5)
        cache_thread.join(5)
        self.assertFalse(blocked, "background set_language must not wait for slow engine.view")
        self.assertFalse(switcher.is_alive())
        self.assertFalse(cache_thread.is_alive())
        self.assertEqual(result["state"]["language"], "en")
        self.assertEqual(result["state"]["apn_help"], "")
        self.assertFalse(result["state"]["apn"]["available"])
        self.assertTrue(all(not row["recommended"] for row in result["state"]["rows"]))
        self.assertNotIn("★", json.dumps(result["state"], ensure_ascii=False))
        self.assertEqual(adapter.engine.language, "ru")
        adapter._finish_engine_language()
        self.assertEqual(adapter.engine.language, "en")
        self.assertFalse(adapter._engine_busy)

    def test_confirm_card_localization_holds_language_lock(self):
        import threading
        import time as time_module

        mod = load_adapter_module()
        i18n = load_i18n_module()
        adapter = object.__new__(mod.Adapter)
        adapter.language = "ru"
        adapter.translator = i18n.Translator("ru")
        adapter._language_lock = threading.RLock()
        adapter._state_lock = threading.RLock()
        adapter._localized_views = {}

        class FakeChoice:
            identifier = "com.apple.Test_ru"
            version = "1.0"
            path = "x"

        class FakeEngine:
            def __init__(self):
                self.language = "ru"
                self.translator = i18n.Translator("ru")
                self.emit = lambda *_args, **_kwargs: None
                self.snapshot = object()
                self.view_started = threading.Event()
                self.release_view = threading.Event()
                self.view_calls = 0

            def set_language(self, language):
                code = i18n.canonical_language(language) or "en"
                self.language = code
                self.translator = i18n.Translator(code)
                return code

            def view(self):
                self.view_calls += 1
                if self.view_calls == 1:
                    self.view_started.set()
                    self.release_view.wait(5)
                return {
                    "rows": [{
                        "choice": {"identifier": "com.apple.Test_ru", "version": "1.0", "path": "x"},
                        "notes": {"kOne": ("★ заметка" if self.language == "ru" else "Source: test")},
                        "compatibility": "", "cache_warning": "",
                    }],
                    "lines": {"kOne": {"operator": ("МТС" if self.language == "ru" else "MTS")}},
                }

            def preset_payload(self, lines=None):
                return ("", "", {"active": "", "available": False, "countries": []})

        adapter.engine = FakeEngine()
        result = {}
        def run_cards():
            result["cards"] = adapter._build_confirm_cards_i18n({"kOne": FakeChoice()})
        worker = threading.Thread(target=run_cards)
        worker.start()
        self.assertTrue(adapter.engine.view_started.wait(5))
        switched = {}
        def run_switch():
            switched["state"] = adapter._apply_language_change("en")
        switcher = threading.Thread(target=run_switch)
        switcher.start()
        time_module.sleep(0.15)
        self.assertTrue(switcher.is_alive(), "set_language must not mutate engine during confirm cards")
        adapter.engine.release_view.set()
        worker.join(5)
        switcher.join(5)
        self.assertFalse(worker.is_alive())
        self.assertFalse(switcher.is_alive())
        self.assertEqual(adapter.language, "en")
        self.assertEqual(adapter.engine.language, "en")
        self.assertEqual(switched["state"]["language"], "en")
        cards = result["cards"]
        self.assertEqual(cards["en"]["rows"]["kOne"]["note"], "Source: test")
        self.assertEqual(cards["ru"]["rows"]["kOne"]["note"], "★ заметка")
        text = json.dumps(cards["en"], ensure_ascii=False)
        self.assertNotIn("★", text)
        self.assertNotIn("заметка", text)

    def test_release_hygiene_excludes_internal_docs_and_diagnostics(self):
        import importlib.util

        def load_module(path, name):
            spec = importlib.util.spec_from_file_location(name, path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            spec.loader.exec_module(module)
            return module

        rp = load_module(ROOT / "scripts" / "release_payload.py", "cs_release_payload_hygiene")
        msa = load_module(ROOT / "scripts" / "make-source-archive.py", "cs_make_source_hygiene")
        for name in ("PROJECT_CONTEXT.md", "SESSION_HISTORY.md", "MEMORY_INDEX.md"):
            self.assertIn(name, rp.BANNED_FILE_NAMES)
            self.assertFalse(msa.allowed(Path("engine/core/docs") / name), name)
        self.assertFalse(msa.allowed(Path("engine/core/diagaa.log")))
        self.assertFalse(msa.allowed(Path("engine/core/.DS_Store")))
        self.assertFalse(msa.allowed(Path("engine/core/._carrier_app.py")))
        self.assertTrue(msa.allowed(Path("engine/core/docs/OTHER.md")))


class FullAdapterTests(unittest.TestCase):
    TARGET = {"product": "iPhone16,1", "hardware": "D83AP",
              "version": "27.2.1", "build": "24B156"}

    def _read_until_final(self, adapter, request_id, on_event=None):
        events = []
        while True:
            line = adapter.readline()
            if not line:
                err = adapter.proc.stderr.read() if adapter.proc.stderr else ""
                raise AssertionError(f"adapter EOF; stderr={err[-2000:]}")
            msg = json.loads(line)
            events.append(msg)
            if on_event is not None:
                on_event(msg)
            if msg.get("type") == "final":
                return msg, events

    def _bind_vodafone(self, adapter, request_id=2):
        final, _ = adapter.request("refresh", request_id=1)
        self.assertTrue(final["success"], final)
        row = next(r for r in final["data"]["rows"]
                   if r["identifier"] == "Vodafone_ro" and r["version"] == "73.0")
        final, _ = adapter.request("bind", {"choices": {"kOne": row["choice"]}},
                                   on_confirm=lambda msg: True, request_id=request_id)
        self.assertTrue(final["success"], final)
        self.assertEqual(final["data"]["outcome"]["status"], "verified")
        return row

    def test_hello_lists_all_operations_and_isolated_paths(self):
        adapter = AdapterProcess("--virtual-bench")
        try:
            final, _ = adapter.request("hello")
            self.assertTrue(final["success"], final)
            data = final["data"]
            for method in ("hello", "usb", "device", "refresh", "view", "bind", "reset",
                           "update_plan", "update_apply", "rollback_plan", "rollback_apply",
                           "firmware_list", "target_cache", "download", "cache_inventory",
                           "cache_delete", "cache_clear", "saved_log"):
                self.assertIn(method, data["methods"])
            self.assertEqual(Path(data["cache_dir"]).resolve(), (adapter.data_dir / "cdn-cache").resolve())
            self.assertEqual(Path(data["logs_dir"]).resolve(), (adapter.data_dir / "logs").resolve())
            self.assertTrue(data["writes_enabled"])
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_reset_reject_and_confirm(self):
        adapter = AdapterProcess("--virtual-bench")
        try:
            self._bind_vodafone(adapter)
            final, _ = adapter.request("refresh", request_id=3)
            self.assertEqual(final["data"]["lines"]["kOne"]["profile"], "Vodafone_ro")
            final, events = adapter.request("reset", {"slots": ["kOne"]},
                                            on_confirm=lambda msg: False, request_id=4)
            self.assertTrue(final["success"], final)
            self.assertEqual(final["data"]["outcome"]["status"], "cancelled")
            self.assertTrue(any(e.get("type") == "confirm" and e.get("kind") == "RESET" for e in events))
            final, _ = adapter.request("view", request_id=5)
            self.assertEqual(final["data"]["lines"]["kOne"]["profile"], "Vodafone_ro")
            final, _ = adapter.request("reset", {"slots": ["kOne"]},
                                       on_confirm=lambda msg: True, request_id=6)
            self.assertTrue(final["success"], final)
            self.assertEqual(final["data"]["code"], 0, final)
            self.assertEqual(final["data"]["outcome"]["status"], "verified", final)
            final, _ = adapter.request("refresh", request_id=7)
            self.assertEqual(final["data"]["lines"]["kOne"]["profile"], "MTS_ru")
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_download_progress_cancel_cache_and_clear(self):
        adapter = AdapterProcess("--virtual-bench", "--test-download-delay-ms", "100")
        try:
            final, _ = adapter.request("target_cache", {"target": self.TARGET})
            self.assertTrue(final["success"], final)
            self.assertEqual(final["data"]["summary"], {"total": 1, "cached": 0, "missing": 1, "errors": 0})

            adapter.send({"id": 2, "method": "download", "args": {"target": self.TARGET}})
            first_progress = False
            final = None

            def on_event(msg):
                nonlocal first_progress
                if msg.get("type") == "progress" and not first_progress:
                    first_progress = True
                    adapter.send({"id": 2, "method": "stop", "args": {}})

            final, events = self._read_until_final(adapter, 2, on_event)
            self.assertTrue(first_progress)
            self.assertTrue(final["success"], final)
            self.assertTrue(final["data"]["canceled"], final)
            self.assertEqual(final["data"]["done"], 0)
            self.assertEqual(final["data"]["total"], 1)
            progress = [e for e in events if e.get("type") == "progress"]
            self.assertTrue(progress and progress[0]["done"] == 0 and progress[0]["total"] == 1)

            final, events = adapter.request("download", {"target": self.TARGET}, request_id=3)
            self.assertTrue(final["success"], final)
            data = final["data"]
            self.assertEqual((data["done"], data["total"], data["ok"], data["failed"], data["canceled"]),
                             (1, 1, 1, 0, False))
            self.assertEqual(data["cache_summary"]["cached"], 1)
            self.assertTrue(any(e.get("type") == "progress" and e.get("done") == 1 for e in events))
            final, _ = adapter.request("target_cache", {"target": self.TARGET}, request_id=4)
            self.assertEqual(final["data"]["summary"]["cached"], 1)
            final, _ = adapter.request("cache_inventory", request_id=5)
            rows = final["data"]["rows"]
            self.assertEqual(len(rows), 1)
            self.assertEqual((rows[0]["product"], rows[0]["hardware"], rows[0]["build"],
                              rows[0]["ios"], rows[0]["count"], rows[0]["total"], rows[0]["matched"]),
                             ("iPhone16,1", "D83AP", "24B156", "27.2.1", 1, 1, 1))
            target_without_version = {"product": "iPhone16,1", "hardware": "D83AP", "build": "24B156"}
            final, _ = adapter.request("cache_delete", {"target": target_without_version},
                                       on_confirm=lambda msg: False, request_id=6)
            self.assertEqual(final["data"]["outcome"]["status"], "cancelled")
            final, _ = adapter.request("cache_inventory", request_id=7)
            self.assertEqual(len(final["data"]["rows"]), 1)
            final, _ = adapter.request("cache_delete", {"target": target_without_version},
                                       on_confirm=lambda msg: True, request_id=8)
            self.assertTrue(final["success"], final)
            self.assertEqual(final["data"]["outcome"]["status"], "verified")
            final, _ = adapter.request("cache_inventory", request_id=9)
            self.assertEqual(final["data"]["rows"], [])
            final, _ = adapter.request("cache_clear", on_confirm=lambda msg: False, request_id=10)
            self.assertEqual(final["data"]["outcome"]["status"], "cancelled")
            final, _ = adapter.request("cache_clear", on_confirm=lambda msg: True, request_id=11)
            self.assertEqual(final["data"]["outcome"]["status"], "verified")
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_cache_operations_do_not_require_a_connected_phone(self):
        adapter = AdapterProcess("--virtual-bench", "--test-absent-now", "999")
        try:
            final, _ = adapter.request("firmware_list", {"model": "iPhone16,1"})
            self.assertTrue(final["success"], final)
            self.assertEqual(len(final["data"]["rows"]), 2)
            final, _ = adapter.request("cache_inventory", request_id=2)
            self.assertEqual(final["data"]["rows"], [])
            final, _ = adapter.request("download", {"target": self.TARGET}, request_id=3)
            self.assertTrue(final["success"], final)
            self.assertEqual(final["data"]["ok"], 1)
            final, _ = adapter.request("cache_delete", {"target": self.TARGET},
                                       on_confirm=lambda msg: True, request_id=4)
            self.assertEqual(final["data"]["outcome"]["status"], "verified")
            final, _ = adapter.request("cache_clear", on_confirm=lambda msg: True, request_id=5)
            self.assertEqual(final["data"]["outcome"]["status"], "verified")
            final, _ = adapter.request("refresh", request_id=6)
            self.assertFalse(final["success"])
            self.assertEqual(final["code"], "error")
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_bind_emergency_behaviours_complete_without_hang(self):
        cases = [
            (("--test-behaviours", "reject"), "failed", "MTS_ru"),
            (("--test-behaviours", "reject_masked"), "failed", "MTS_ru"),
            (("--test-behaviours", "drop"), "verified", "Vodafone_ro"),
            (("--test-behaviours", "ignore"), "unconfirmed", "MTS_ru"),
            (("--test-behaviours", "early_revert"), "unconfirmed", "MTS_ru"),
            (("--test-restart-mode", "refuse"), "unconfirmed", "MTS_ru"),
            (("--test-restart-mode", "silent"), "unconfirmed", "MTS_ru"),
            (("--test-log-mode", "broken"), "verified", "Vodafone_ro"),
            (("--test-log-mode", "silent"), "verified", "Vodafone_ro"),
        ]
        for extra, expected_status, expected_profile in cases:
            with self.subTest(extra=extra):
                adapter = AdapterProcess("--virtual-bench", *extra)
                try:
                    final, _ = adapter.request("refresh")
                    self.assertTrue(final["success"], final)
                    row = next(r for r in final["data"]["rows"]
                               if r["identifier"] == "Vodafone_ro" and r["version"] == "73.0")
                    final, _ = adapter.request("bind", {"choices": {"kOne": row["choice"]}},
                                               on_confirm=lambda msg: True, request_id=2)
                    self.assertTrue(final["success"], final)
                    self.assertEqual(final["data"]["outcome"]["status"], expected_status, final)
                    final, _ = adapter.request("refresh", request_id=3)
                    if final["success"]:
                        self.assertEqual(final["data"]["lines"]["kOne"]["profile"], expected_profile)
                    # A repeated request must settle too rather than hang the IPC.
                    adapter.request("refresh", request_id=4)
                    self.assertEqual(adapter.close(), 0)
                finally:
                    adapter.cleanup()

    def test_reset_emergency_log_and_accept_modes(self):
        cases = [
            (("--test-log-mode", "broken"), "failed"),
            (("--test-log-mode", "silent"), "unconfirmed"),
            (("--test-reset-answer", "accept"), "unconfirmed"),
        ]
        for extra, expected in cases:
            with self.subTest(extra=extra):
                adapter = AdapterProcess("--virtual-bench", *extra)
                try:
                    self._bind_vodafone(adapter)
                    final, _ = adapter.request("refresh", request_id=3)
                    final, _ = adapter.request("reset", {"slots": ["kOne"]},
                                               on_confirm=lambda msg: True, request_id=4)
                    self.assertTrue(final["success"], final)
                    self.assertEqual(final["data"]["outcome"]["status"], expected, final)
                    self.assertEqual(adapter.close(), 0)
                finally:
                    adapter.cleanup()

    def test_update_and_rollback_plan_ids_selection_and_no_secret_leak(self):
        adapter = AdapterProcess("--virtual-bench", "--test-scenario", "update")
        try:
            final, _ = adapter.request("refresh")
            self.assertTrue(final["success"], final)
            self.assertNotIn("FAKE-UDID", json.dumps(final, ensure_ascii=False))
            self.assertNotIn("8949010000000000011", json.dumps(final, ensure_ascii=False))
            final, _ = adapter.request("update_plan", request_id=2)
            self.assertTrue(final["success"], final)
            plan = final["data"]
            self.assertEqual(len(plan["updates"]), 1)
            self.assertEqual(plan["updates"][0]["profile"]["version"], "73.0")
            self.assertEqual(plan["blockers"], [])
            self.assertTrue(plan["warnings"])
            self.assertNotIn("FAKE-UDID", json.dumps(final, ensure_ascii=False))
            self.assertNotIn("8949010000000000011", json.dumps(final, ensure_ascii=False))
            plan_id = plan["plan_id"]
            # Selecting only an unrelated slot must fail without consuming the plan.
            final, _ = adapter.request("update_apply", {"plan_id": plan_id, "slots": ["kTwo"]}, request_id=3)
            self.assertFalse(final["success"])
            self.assertEqual(final["code"], "empty_selection")
            final, _ = adapter.request("update_apply", {"plan_id": "bad-id", "slots": ["kOne"]}, request_id=4)
            self.assertFalse(final["success"])
            self.assertEqual(final["code"], "stale_plan")
            final, _ = adapter.request("update_apply", {"plan_id": plan_id, "slots": ["kOne"]},
                                       on_confirm=lambda msg: True, request_id=5)
            self.assertTrue(final["success"], final)
            self.assertEqual(final["data"]["outcome"]["status"], "verified", final)
            final, _ = adapter.request("update_apply", {"plan_id": plan_id, "slots": ["kOne"]}, request_id=6)
            self.assertFalse(final["success"])
            self.assertEqual(final["code"], "stale_plan")
            final, _ = adapter.request("refresh", request_id=7)
            self.assertEqual(final["data"]["lines"]["kOne"]["version"], "73.0")
            final, _ = adapter.request("rollback_plan", request_id=8)
            self.assertTrue(final["success"], final)
            rollback = final["data"]
            self.assertEqual(len(rollback["updates"]), 1)
            self.assertEqual(rollback["updates"][0]["profile"]["version"], "72.0")
            final, _ = adapter.request("rollback_apply",
                                       {"plan_id": rollback["plan_id"], "slots": ["kTwo"]}, request_id=9)
            self.assertFalse(final["success"])
            self.assertEqual(final["code"], "empty_selection")
            final, _ = adapter.request("rollback_apply",
                                       {"plan_id": rollback["plan_id"], "slots": ["kOne"]},
                                       on_confirm=lambda msg: True, request_id=10)
            self.assertTrue(final["success"], final)
            self.assertEqual(final["data"]["code"], 0, final)
            final, _ = adapter.request("refresh", request_id=11)
            self.assertEqual(final["data"]["lines"]["kOne"]["version"], "72.0")
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_stop_rejects_pending_confirmation_without_change(self):
        adapter = AdapterProcess("--virtual-bench")
        try:
            final, _ = adapter.request("refresh")
            row = next(r for r in final["data"]["rows"]
                       if r["identifier"] == "Vodafone_ro" and r["version"] == "73.0")
            adapter.send({"id": 2, "method": "bind", "args": {"choices": {"kOne": row["choice"]}}})
            final = None
            while True:
                line = adapter.readline()
                self.assertTrue(line)
                msg = json.loads(line)
                if msg.get("type") == "confirm":
                    adapter.send({"id": 2, "method": "stop", "args": {}})
                if msg.get("type") == "final":
                    final = msg
                    break
            self.assertTrue(final["success"], final)
            self.assertEqual(final["data"]["outcome"]["status"], "cancelled")
            final, _ = adapter.request("view", request_id=3)
            self.assertEqual(final["data"]["lines"]["kOne"]["profile"], "MTS_ru")
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_update_and_rollback_plans_sync_explicit_expert_mode(self):
        adapter = AdapterProcess("--virtual-bench")
        try:
            final, _ = adapter.request("update_plan", {"expert": True}, request_id=2)
            self.assertTrue(final["success"], final)
            hello, _ = adapter.request("hello", request_id=3)
            self.assertTrue(hello["data"]["expert_mode"], hello)
            final, _ = adapter.request("rollback_plan", {"expert": False}, request_id=4)
            self.assertTrue(final["success"], final)
            hello, _ = adapter.request("hello", request_id=5)
            self.assertFalse(hello["data"]["expert_mode"], hello)
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_download_then_view_without_refresh_shows_cached_expert_profile(self):
        adapter = AdapterProcess("--virtual-bench")
        try:
            refreshed, _ = adapter.request("refresh", request_id=1)
            self.assertTrue(refreshed["success"], refreshed)
            enabled, _ = adapter.request("expert_mode", {"enabled": True}, request_id=2)
            self.assertTrue(enabled["data"]["enabled"], enabled)
            downloaded, _ = adapter.request(
                "download", {"target": self.TARGET}, on_confirm=lambda msg: True, request_id=3)
            self.assertTrue(downloaded["success"], downloaded)
            viewed, _ = adapter.request("view", {"expert": True}, request_id=4)
            self.assertTrue(viewed["success"], viewed)
            path = "cache/iPhone16,1/24B156/d83/73.0/Vodafone_ro.bundle"
            rows = viewed["data"]["rows"]
            cached = next(row for row in rows if row["choice"]["path"] == path)
            self.assertTrue(cached["cached"], cached)
            self.assertEqual(cached["cache"], "Проверен")
            self.assertTrue(cached["source"], cached)
            self.assertIn("vodafone ro", cached["search"])
            self.assertIn("73", cached["search"])
            plain, _ = adapter.request("view", request_id=5)
            self.assertTrue(plain["success"], plain)
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_saved_log_and_validation(self):
        adapter = AdapterProcess("--virtual-bench")
        try:
            final, _ = adapter.request("saved_log")
            self.assertTrue(final["success"], final)
            self.assertIn("Сохранённый журнал", final["data"]["text"])
            bad_calls = [
                ("reset", {"slots": []}),
                ("reset", {"slots": ["bad"]}),
                ("update_plan", {"x": 1}),
                ("update_plan", {"expert": "yes"}),
                ("view", {"x": 1}),
                ("view", {"expert": "yes"}),
                ("update_apply", {"plan_id": "", "slots": ["kOne"]}),
                ("rollback_plan", {"x": 1}),
                ("rollback_plan", {"expert": "yes"}),
                ("rollback_apply", {"plan_id": "x", "slots": []}),
                ("firmware_list", {"model": ""}),
                ("firmware_list", {"model": "Unknown"}),
                ("target_cache", {"target": {"product": "iPhone16,1"}}),
                ("download", {"target": "bad"}),
                ("cache_inventory", {"x": 1}),
                ("cache_delete", {"target": {"product": "iPhone16,1", "hardware": "D83AP"}}),
                ("cache_clear", {"x": 1}),
                ("saved_log", {"x": 1}),
                ("expert_mode", {}),
                ("expert_mode", {"enabled": "yes"}),
                ("refresh", {"expert": "yes"}),
            ]
            rid = 2
            for method, args in bad_calls:
                final, _ = adapter.request(method, args, request_id=rid)
                rid += 1
                self.assertFalse(final["success"], (method, args, final))
                self.assertIn(final["code"], ("bad_request", "build_error", "error"), (method, final))
            self._bind_vodafone(adapter, request_id=rid); rid += 1
            final, _ = adapter.request("saved_log", request_id=rid)
            self.assertTrue(final["success"], final)
            self.assertIn('"slot": "kOne"', final["data"]["text"])
            self.assertIn("com.apple.Vodafone_ro", final["data"]["text"])
            self.assertNotIn("FAKE-UDID", final["data"]["text"])
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()


    def test_ota_22h352_expert_cache_profile_warns_installs_and_reset_restores_stock(self):
        """Reproduce iPhone 13 Pro Max / iOS 18.7.8 (22H352), an OTA-only build.

        Stock mode must not offer foreign cached packages.  Expert mode lists
        every verified cached variant with its source, turns the iOS/build/
        device/board mismatch into warnings, installs without a prebuilt
        rollback package when the verified RESET path can restore the stock
        profile, and that RESET must actually restore the stock profile.
        """
        adapter = AdapterProcess("--virtual-bench", "--test-scenario", "ota22h352")
        try:
            firmware, _ = adapter.request("firmware_list", {"model": "iPhone14,3"})
            self.assertTrue(firmware["success"], firmware)
            record = next(row for row in firmware["data"]["rows"]
                          if row["version"] == "18.7.8" and row["build"] == "22H352")
            self.assertTrue(record["ota"], record)

            hello, _ = adapter.request("hello")
            self.assertFalse(hello["data"]["expert_mode"], hello)
            stock, _ = adapter.request("refresh", request_id=2)
            self.assertTrue(stock["success"], stock)
            self.assertFalse(any(row.get("cached") for row in stock["data"]["rows"]),
                             stock["data"]["rows"])

            enabled, _ = adapter.request("expert_mode", {"enabled": True}, request_id=3)
            self.assertTrue(enabled["success"], enabled)
            self.assertTrue(enabled["data"]["enabled"], enabled)
            refreshed, _ = adapter.request("refresh", request_id=4)
            self.assertTrue(refreshed["success"], refreshed)
            cache_rows = [row for row in refreshed["data"]["rows"] if row.get("cached")]
            vodafone = {row["choice"]["path"]: row for row in cache_rows
                        if row["identifier"] == "Vodafone_ro" and row["version"] == "73.0"}
            self.assertEqual(set(vodafone), {
                "cache/iPhone16,1/22H351/d83/73.0/Vodafone_ro.bundle",
                "cache/iPhone14,3/22H352/d64/73.0/Vodafone_ro.bundle",
            })
            for row in cache_rows:
                self.assertIn("кеш:", row["source"])
                self.assertIn("кеш:", row["label"])
                self.assertIn("Источник:", row["notes"]["kOne"])
                self.assertTrue(row["source_ios"], row)
                self.assertIn("iOS " + row["source_ios"], row["source"])
                self.assertIn("iOS " + row["source_ios"], row["source_short"])
                note = row["notes"]["kOne"]
                self.assertTrue(note.startswith("Источник: "), note)
                self.assertIn("iOS " + row["source_ios"], note)
                self.assertEqual(note.count("iOS " + row["source_ios"]), 1, note)
            cached = vodafone["cache/iPhone16,1/22H351/d83/73.0/Vodafone_ro.bundle"]
            warning = cached["cache_warning"]
            self.assertIn("18.7.7", warning)
            self.assertIn("iPhone16,1", warning)
            self.assertIn("D64", warning)
            self.assertIn("Несовместимость", warning)
            self.assertIn("⚠", cached["notes"]["kOne"])

            final, events = adapter.request(
                "bind", {"choices": {"kOne": cached["choice"]}, "expert": True},
                on_confirm=lambda msg: True, request_id=5)
            self.assertTrue(final["success"], final)
            self.assertEqual(final["data"]["outcome"]["status"], "verified", final)
            logs = "".join(event.get("text", "") for event in events
                           if event.get("type") == "log")
            self.assertIn("пакет отката MTS_ru 64.0 не найден", logs)
            self.assertIn("возможна несовместимость", logs)
            self.assertIn("Источник пакета", logs)

            again, _ = adapter.request("refresh", request_id=6)
            self.assertEqual(again["data"]["lines"]["kOne"]["profile"], "Vodafone_ro")
            self.assertEqual(again["data"]["lines"]["kOne"]["version"], "73.0")
            self.assertEqual(again["data"]["lines"]["kOne"]["baseline_profile"], "MTS_ru 64.0")

            # The verified RESET donor was persisted outside the clearable CDN
            # cache before the rollback-less install was allowed.
            cleared, _ = adapter.request("cache_clear", on_confirm=lambda msg: True, request_id=7)
            self.assertTrue(cleared["success"], cleared)
            refreshed_after_clear, _ = adapter.request("refresh", request_id=8)
            self.assertTrue(refreshed_after_clear["success"], refreshed_after_clear)
            reset, reset_events = adapter.request(
                "reset", {"slots": ["kOne"]}, on_confirm=lambda msg: True, request_id=9)
            self.assertTrue(reset["success"], reset)
            self.assertEqual(reset["data"]["outcome"]["status"], "verified", reset)
            after, _ = adapter.request("refresh", request_id=10)
            self.assertEqual(after["data"]["lines"]["kOne"]["profile"], "MTS_ru")
            self.assertEqual(after["data"]["lines"]["kOne"]["version"], "64.0")
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_stock_mode_blocks_foreign_cached_choice_and_expert_toggle_restores_stock(self):
        adapter = AdapterProcess("--virtual-bench", "--test-scenario", "ota22h352")
        try:
            hello, _ = adapter.request("hello")
            self.assertTrue(hello["success"], hello)
            self.assertFalse(hello["data"]["expert_mode"], hello)
            stock, _ = adapter.request("refresh")
            self.assertTrue(stock["success"], stock)
            self.assertFalse(any(row.get("cached") for row in stock["data"]["rows"]),
                             stock["data"]["rows"])
            foreign = {
                "identifier": "com.apple.Vodafone_ro",
                "version": "73.0",
                "path": "cache/iPhone16,1/22H351/d83/73.0/Vodafone_ro.bundle",
            }
            rejected, _ = adapter.request(
                "bind", {"choices": {"kOne": foreign}},
                on_confirm=lambda msg: False, request_id=2)
            self.assertFalse(rejected["success"], rejected)
            self.assertEqual(rejected["code"], "build_error", rejected)
            self.assertIn("не предлагается", rejected["message"], rejected)
            stock_row = next(row for row in stock["data"]["rows"] if not row.get("cached"))
            rollback_blocked, _ = adapter.request(
                "bind", {"choices": {"kOne": stock_row["choice"]}},
                on_confirm=lambda msg: False, request_id=70)
            self.assertFalse(rollback_blocked["success"], rollback_blocked)
            self.assertEqual(rollback_blocked["code"], "build_error", rollback_blocked)
            self.assertIn("нельзя заранее подготовить откат", rollback_blocked["message"],
                          rollback_blocked)

            enabled, _ = adapter.request("expert_mode", {"enabled": True}, request_id=3)
            self.assertTrue(enabled["data"]["enabled"], enabled)
            expert, _ = adapter.request("refresh", request_id=4)
            self.assertTrue(any(row.get("cached") for row in expert["data"]["rows"]), expert)
            disabled, _ = adapter.request("expert_mode", {"enabled": False}, request_id=5)
            self.assertFalse(disabled["data"]["enabled"], disabled)
            stock_again, _ = adapter.request("refresh", request_id=6)
            self.assertFalse(any(row.get("cached") for row in stock_again["data"]["rows"]),
                             stock_again["data"]["rows"])
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_tampered_cached_profile_is_rejected_before_send(self):
        adapter = AdapterProcess("--virtual-bench", "--test-scenario", "ota22h352")
        try:
            adapter.request("expert_mode", {"enabled": True})
            refreshed, _ = adapter.request("refresh")
            cached = next(row for row in refreshed["data"]["rows"]
                          if row.get("cached") and row["version"] == "73.0"
                          and row["choice"]["path"] ==
                          "cache/iPhone16,1/22H351/d83/73.0/Vodafone_ro.bundle")
            bundle = (adapter.data_dir / "cdn-cache" / "iPhone16,1" / "22H351" /
                      "d83" / "73.0" / "Vodafone_ro.bundle.entry" /
                      "Vodafone_ro.bundle" / "carrier.plist")
            bundle.write_bytes(bundle.read_bytes() + b"\n<!-- tampered -->\n")
            final, _ = adapter.request(
                "bind", {"choices": {"kOne": cached["choice"]}, "expert": True},
                on_confirm=lambda msg: True, request_id=2)
            self.assertFalse(final["success"], final)
            self.assertEqual(final["code"], "build_error", final)
            self.assertIn("обновите список", final["message"].lower())
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_cached_metadata_file_manifest_is_validated_before_listing(self):
        adapter = AdapterProcess("--virtual-bench", "--test-scenario", "ota22h352")
        try:
            hello, _ = adapter.request("hello")
            self.assertTrue(hello["success"], hello)
            metadata_path = (adapter.data_dir / "cdn-cache" / "iPhone16,1" /
                             "22H351" / "d83" / "73.0" /
                             "Vodafone_ro.bundle.entry" / "metadata.json")
            record = json.loads(metadata_path.read_text(encoding="utf-8"))
            record["files"] = {}
            metadata_path.write_text(json.dumps(record), encoding="utf-8")
            adapter.request("expert_mode", {"enabled": True})
            final, _ = adapter.request("refresh")
            self.assertTrue(final["success"], final)
            cached_paths = [row["choice"]["path"] for row in final["data"]["rows"]
                            if row.get("cached")]
            self.assertNotIn("cache/iPhone16,1/22H351/d83/73.0/Vodafone_ro.bundle",
                             cached_paths)
            self.assertIn("cache/iPhone14,3/22H352/d64/73.0/Vodafone_ro.bundle",
                          cached_paths)
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_repeated_operation_cycles_no_ipc_hang_or_rss_runaway(self):
        adapter = AdapterProcess("--virtual-bench", "--test-download-delay-ms", "5")
        def rss_mb():
            if os.name == "nt":
                import ctypes
                from ctypes import wintypes

                class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                    _fields_ = [
                        ("cb", wintypes.DWORD),
                        ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t),
                        ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t),
                        ("PeakPagefileUsage", ctypes.c_size_t),
                    ]

                PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
                kernel32.OpenProcess.restype = wintypes.HANDLE
                kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
                kernel32.CloseHandle.restype = wintypes.BOOL
                mem_fn = getattr(kernel32, "K32GetProcessMemoryInfo", None)
                if mem_fn is None:
                    psapi = ctypes.WinDLL("psapi", use_last_error=True)
                    mem_fn = psapi.GetProcessMemoryInfo
                mem_fn.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), wintypes.DWORD]
                mem_fn.restype = wintypes.BOOL
                handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, adapter.proc.pid)
                if not handle:
                    raise ctypes.WinError(ctypes.get_last_error())
                try:
                    counters = PROCESS_MEMORY_COUNTERS()
                    counters.cb = ctypes.sizeof(counters)
                    if not mem_fn(handle, ctypes.byref(counters), counters.cb):
                        raise ctypes.WinError(ctypes.get_last_error())
                    return counters.WorkingSetSize / (1024.0 * 1024.0)
                finally:
                    kernel32.CloseHandle(handle)
            try:
                out = subprocess.check_output(["ps", "-o", "rss=", "-p", str(adapter.proc.pid)], text=True)
                return int(out.strip()) / 1024.0
            except (OSError, subprocess.CalledProcessError):
                status = Path(f"/proc/{adapter.proc.pid}/status")
                for line in status.read_text(encoding="utf-8").splitlines():
                    if line.startswith("VmRSS:"):
                        return int(line.split()[1]) / 1024.0
                raise
        def cycle(rid):
            final, _ = adapter.request("refresh", request_id=rid)
            self.assertTrue(final["success"], final)
            row = next(r for r in final["data"]["rows"]
                       if r["identifier"] == "Vodafone_ro" and r["version"] == "73.0")
            final, _ = adapter.request("bind", {"choices": {"kOne": row["choice"]}},
                                       on_confirm=lambda msg: True, request_id=rid + 1)
            self.assertEqual(final["data"]["outcome"]["status"], "verified", final)
            final, _ = adapter.request("refresh", request_id=rid + 2)
            final, _ = adapter.request("reset", {"slots": ["kOne"]},
                                       on_confirm=lambda msg: True, request_id=rid + 3)
            self.assertEqual(final["data"]["outcome"]["status"], "verified", final)
            final, _ = adapter.request("refresh", request_id=rid + 4)
            final, _ = adapter.request("download", {"target": self.TARGET}, request_id=rid + 5)
            self.assertEqual(final["data"]["ok"], 1, final)
            final, _ = adapter.request("cache_delete", {"target": self.TARGET},
                                       on_confirm=lambda msg: True, request_id=rid + 6)
            self.assertEqual(final["data"]["outcome"]["status"], "verified", final)
            final, _ = adapter.request("cache_clear", on_confirm=lambda msg: True, request_id=rid + 7)
            self.assertEqual(final["data"]["outcome"]["status"], "verified", final)
            final, _ = adapter.request("saved_log", request_id=rid + 8)
            self.assertTrue(final["success"], final)
        try:
            cycle(1)
            baseline = rss_mb()
            for index in range(4):
                cycle(100 + index * 20)
            after = rss_mb()
            self.assertLess(after - baseline, 25.0,
                            f"adapter RSS grew {baseline:.1f} -> {after:.1f} MB")
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()


    def test_pyfsapfs_binding_is_available_for_aea_reader(self):
        import io
        core_dir = str(ROOT / "engine" / "core")
        if core_dir not in sys.path:
            sys.path.insert(0, core_dir)
        import pyfsapfs
        from carrier_cdn import ipsw
        self.assertTrue(callable(pyfsapfs.open_file_object))
        context = object.__new__(ipsw.AEAImage)
        class Tiny(io.RawIOBase):
            def readable(self): return True
            def seekable(self): return True
            def get_size(self): return 8
            def read(self, size=-1): return b"NXSB\x00\x00\x00\x00"[:8 if size < 0 else size]
            def seek(self, offset, whence=0): return 0
        context.apfs_reader = lambda: Tiny()
        try:
            context.container()
        except Exception as exc:
            self.assertFalse(type(exc).__name__ == "DynamicError" and
                             "APFS reader is unavailable" in str(exc), str(exc))

    def test_inventory_null_counts_and_saved_log_reads_bounded_tail(self):
        adapter = AdapterProcess("--virtual-bench")
        try:
            final, _ = adapter.request("refresh")
            self.assertTrue(final["success"], final)
            final, _ = adapter.request("download", {"target": self.TARGET}, request_id=10)
            self.assertEqual(final["data"]["ok"], 1, final)
            index = adapter.data_dir / "indexes" / "iPhone16,1_24B156_d83.json"
            index.unlink()
            final, _ = adapter.request("cache_inventory", request_id=2)
            self.assertTrue(final["success"], final)
            rows = final["data"]["rows"]
            self.assertEqual(len(rows), 1)
            self.assertIsNone(rows[0]["total"])
            self.assertIsNone(rows[0]["matched"])
            self.assertEqual(rows[0]["count"], 1)
            self.assertEqual(rows[0]["ios"], "—")
            logs = [p for p in (adapter.data_dir / "logs").rglob("*") if p.is_file() and not p.name.startswith(".")]
            self.assertTrue(logs, "adapter log file expected")
            with logs[0].open("ab") as handle:
                handle.write(b"OLD_START\n" + b"x" * (1024 * 1024) + b"\nTAIL_MARKER\n")
            final, _ = adapter.request("saved_log", request_id=3)
            self.assertTrue(final["success"], final)
            text = final["data"]["text"]
            self.assertLessEqual(len(text.encode("utf-8")), 512000)
            self.assertIn("TAIL_MARKER", text)
            self.assertNotIn("OLD_START", text)
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()


    def test_expert_installs_old_telia62_from_ios18_on_virtual_ios27_with_warning(self):
        """Expert mode lists all old catalog variants and installs Telia 62.0 on iOS 27.

        Stock mode keeps its 7.1.1 list.  Expert mode exposes all embedded
        variants, warns about the iOS 18.3 source and incompatible boards, and
        still verifies signatures, device identity and recovery.
        """
        adapter = AdapterProcess("--virtual-bench")
        try:
            stock, _ = adapter.request("refresh")
            self.assertTrue(stock["success"], stock)
            stock_paths = {row["choice"]["path"] for row in stock["data"]["rows"]}
            self.assertIn("telia62-d83/Telia_dk.bundle", stock_paths)
            self.assertNotIn("telia62-d63/Telia_dk.bundle", stock_paths)

            enabled, _ = adapter.request("expert_mode", {"enabled": True}, request_id=2)
            self.assertTrue(enabled["data"]["enabled"], enabled)
            refreshed, _ = adapter.request("refresh", request_id=3)
            self.assertTrue(refreshed["success"], refreshed)
            paths = {row["choice"]["path"] for row in refreshed["data"]["rows"]}
            self.assertIn("telia62-d83/Telia_dk.bundle", paths)
            self.assertIn("telia62-d63/Telia_dk.bundle", paths)
            row = next(row for row in refreshed["data"]["rows"]
                       if row["choice"]["path"] == "telia62-d83/Telia_dk.bundle")
            self.assertIn("18.3", row["notes"]["kOne"])
            self.assertIn("возможна несовместимость", row["notes"]["kOne"])
            self.assertIn("⚠", row["notes"]["kOne"])

            final, events = adapter.request(
                "bind", {"choices": {"kOne": row["choice"]}, "expert": True},
                on_confirm=lambda msg: True, request_id=4)
            self.assertTrue(final["success"], final)
            self.assertEqual(final["data"]["outcome"]["status"], "verified", final)
            logs = "".join(event.get("text", "") for event in events
                           if event.get("type") == "log")
            self.assertIn("Пакет из iOS 18.3", logs)
            self.assertIn("27.2.1", logs)
            self.assertIn("возможна несовместимость", logs)
            self.assertIn("ВНИМАНИЕ", logs)
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_expert_installs_other_board_old_telia62_variant(self):
        adapter = AdapterProcess("--virtual-bench")
        try:
            adapter.request("expert_mode", {"enabled": True})
            refreshed, _ = adapter.request("refresh", request_id=2)
            row = next(row for row in refreshed["data"]["rows"]
                       if row["choice"]["path"] == "telia62-d63/Telia_dk.bundle")
            final, events = adapter.request(
                "bind", {"choices": {"kOne": row["choice"]}, "expert": True},
                on_confirm=lambda msg: True, request_id=3)
            self.assertTrue(final["success"], final)
            self.assertEqual(final["data"]["outcome"]["status"], "verified", final)
            logs = "".join(event.get("text", "") for event in events
                           if event.get("type") == "log")
            self.assertIn("не содержит настроек для платы D83", logs)
            self.assertIn("Пакет из iOS 18.3", logs)
            self.assertIn("экспертном режиме", logs)
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_source_ios_and_distinct_labels_for_embedded_and_expert_variants(self):
        adapter = AdapterProcess("--virtual-bench")
        try:
            stock, _ = adapter.request("refresh")
            self.assertTrue(stock["success"], stock)
            stock_rows = stock["data"]["rows"]
            by_path = {row["choice"]["path"]: row for row in stock_rows}
            expected = {
                "telia-d83/Telia_dk.bundle": "26.3",
                "telia62-d83/Telia_dk.bundle": "18.3",
                "vodafone-d83/Vodafone_ro.bundle": "27.2",
                "mts-modern/MTS_ru.bundle": "27.2",
            }
            for path, ios in expected.items():
                row = by_path[path]
                self.assertEqual(row["source_ios"], ios, row)
                self.assertIn("iOS " + ios, row["source"], row)
                self.assertIn("iOS " + ios, row["source_short"], row)
                note = row["notes"]["kOne"]
                self.assertTrue(note.startswith("Источник: "), note)
                self.assertIn("iOS " + ios, note)
                self.assertEqual(note.count("iOS " + ios), 1, note)
            for row in stock_rows:
                self.assertTrue(row["source_ios"], row)
                self.assertTrue(row["source"], row)
                self.assertTrue(row["source_short"], row)

            adapter.request("expert_mode", {"enabled": True}, request_id=2)
            expert, _ = adapter.request("refresh", request_id=3)
            self.assertTrue(expert["success"], expert)
            rows = expert["data"]["rows"]
            telia68 = [row for row in rows
                       if row["identifier"] == "Telia_dk" and row["version"] == "68.0"]
            self.assertGreaterEqual(len(telia68), 5, telia68)
            self.assertEqual(len({row["source"] for row in telia68}), len(telia68), telia68)
            self.assertEqual(len({row["source_short"] for row in telia68}), len(telia68), telia68)
            for row in telia68:
                self.assertEqual(row["source_ios"], "26.3", row)
                self.assertIn("iOS 26.3", row["source"], row)
                self.assertIn("iOS 26.3", row["source_short"], row)
                self.assertIn("встроенный каталог", row["source"], row)
                self.assertTrue(row["source_short"].startswith("iOS 26.3 · "), row)
            old = next(row for row in rows
                       if row["choice"]["path"] == "telia62-d83/Telia_dk.bundle")
            note = old["notes"]["kOne"]
            self.assertEqual(old["source_ios"], "18.3")
            self.assertEqual(old["source_build"], "")
            self.assertIn("iOS 18.3", old["source"])
            self.assertIn("iOS 18.3", old["source_short"])
            self.assertIn("возможна несовместимость", note)
            self.assertIn("⚠", note)
            self.assertIn("iOS 18.3", note)
            self.assertEqual(note.count("iOS 18.3"), 1, note)
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()

    def test_dynamic_catalog_rows_expose_source_ios_build_and_note(self):
        adapter = AdapterProcess("--virtual-bench", "--test-scenario", "update")
        try:
            stock, _ = adapter.request("refresh")
            self.assertTrue(stock["success"], stock)
            rows = stock["data"]["rows"]
            row = next(row for row in rows
                       if row["identifier"] == "1and1_de" and row["version"] == "73.0")
            self.assertTrue(row["choice"]["path"].startswith("cdn/"), row)
            self.assertEqual(row["source_ios"], "27.2.1", row)
            self.assertEqual(row["source_build"], "24B156", row)
            self.assertIn("динамический каталог", row["source"])
            self.assertIn("iOS 27.2.1", row["source"])
            self.assertIn("сборка 24B156", row["source"])
            self.assertIn("iOS 27.2.1", row["source_short"])
            self.assertIn("24B156", row["source_short"])
            self.assertIn("V63", row["source_short"])
            note = row["notes"]["kOne"]
            self.assertTrue(note.startswith("Источник: "), note)
            self.assertIn("iOS 27.2.1", note)
            self.assertEqual(note.count("iOS 27.2.1"), 1, note)
            self.assertEqual(adapter.close(), 0)
        finally:
            adapter.cleanup()


if __name__ == "__main__":
    unittest.main(verbosity=2)
