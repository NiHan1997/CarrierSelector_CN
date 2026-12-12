"""Test-only isolated virtual iPhone bench (not part of the frozen app)."""
from __future__ import annotations

import contextlib
import ipaddress
import os
import queue
import socket
import tempfile
import threading
import webbrowser
import time
from pathlib import Path
from unittest.mock import patch

from legacy_fixtures.fake_phone import FakePhone, Sim
from release_info import WINDOW_TITLE

_ORIGINAL_GETADDRINFO = socket.getaddrinfo
_ORIGINAL_CONNECT = socket.socket.connect
_ORIGINAL_CONNECT_EX = socket.socket.connect_ex


def _is_loopback(host):
    text = str(host or "")
    if text.lower() in ("localhost", "localhost.localdomain"):
        return True
    try:
        return ipaddress.ip_address(text).is_loopback
    except ValueError:
        return False


def _deny_connection(*args, **kwargs):
    raise OSError("Virtual bench: external socket connections are disabled")


def _guard_getaddrinfo(host, port, *args, **kwargs):
    # Windows asyncio creates its self-pipe through a loopback socketpair.
    if _is_loopback(host):
        return _ORIGINAL_GETADDRINFO(host, port, *args, **kwargs)
    raise OSError("Virtual bench: external socket connections are disabled")


def _guard_connect(sock, address, *args, **kwargs):
    host = address[0] if isinstance(address, tuple) else address
    af_unix = getattr(socket, "AF_UNIX", None)
    if (af_unix is not None and sock.family == af_unix) or _is_loopback(host):
        return _ORIGINAL_CONNECT(sock, address, *args, **kwargs)
    raise OSError("Virtual bench: external socket connections are disabled")


def _guard_connect_ex(sock, address, *args, **kwargs):
    host = address[0] if isinstance(address, tuple) else address
    af_unix = getattr(socket, "AF_UNIX", None)
    if (af_unix is not None and sock.family == af_unix) or _is_loopback(host):
        return _ORIGINAL_CONNECT_EX(sock, address, *args, **kwargs)
    raise OSError("Virtual bench: external socket connections are disabled")


class VirtualIPhoneBench(contextlib.AbstractContextManager):
    def __init__(self, *, ios="27.2.1", build="24B156", product="iPhone16,1",
                 hardware="D83AP", dual_sim=False, visible=False):
        self._tmp = tempfile.TemporaryDirectory(prefix="cs-vbench-")
        self.root = Path(self._tmp.name)
        sims = [Sim("kOne", "250010000000001", "8970100000000000011",
                    "250", "01", "com.apple.MTS_ru", "73.0")]
        if dual_sim:
            sims.append(Sim("kTwo", "250010000000002", "8970100000000000022",
                            "250", "01", "com.apple.MTS_ru", "73.0"))
        self.phone = FakePhone(product=product, hardware=hardware,
                               ios=ios, build=build, sims=sims)
        self.visible = visible
        self._stack = contextlib.ExitStack()
        self.root_window = None
        self.app = None

    def __enter__(self):
        import carrier_app
        from carrier_cdn import integration
        from gui_backend import Engine
        from gui_app import Window
        self._previous_threads = set(threading.enumerate())
        try:
            home = self.root / "home"
            home.mkdir()
            env = {
                "HOME": str(home), "USERPROFILE": str(home),
                "LOCALAPPDATA": str(home / "local"),
                "XDG_DATA_HOME": str(home / "data"),
                "XDG_CACHE_HOME": str(home / "cache"),
                "XDG_STATE_HOME": str(home / "state"),
                "CARRIER_CDN_DISABLE": "1",
                "CARRIER_CDN_OFFLINE": "1",
                "CARRIER_CDN_INDEX_ROOT": str(self.root / "indexes"),
                "CARRIER_CDN_BUNDLE_ROOT": str(self.root / "bundles"),
                "CARRIER_CDN_CACHE_ROOT": str(self.root / "cdn-cache"),
                "CARRIER_CDN_METADATA_ROOT": str(self.root / "metadata"),
            }
            self._stack.enter_context(patch.dict(os.environ, env))
            self._stack.enter_context(patch.object(Path, "home", return_value=home))
            self._stack.enter_context(patch.object(integration, "_LAST_ERROR", None))
            self._stack.enter_context(patch.object(integration, "_PROVIDER", None))
            self._stack.enter_context(patch.object(carrier_app, "_LOG_DIRS", {}))
            self._stack.enter_context(patch.object(carrier_app, "_LOG_UNUSABLE", set()))
            self._stack.enter_context(patch.object(socket, "getaddrinfo", _guard_getaddrinfo))
            for method in ("open", "open_new", "open_new_tab"):
                self._stack.enter_context(patch.object(webbrowser, method, return_value=False))
            self._stack.enter_context(patch.object(socket.socket, "connect", _guard_connect))
            self._stack.enter_context(patch.object(socket.socket, "connect_ex", _guard_connect_ex))
            self._stack.enter_context(self.phone.attached())
            self._stack.enter_context(patch.object(carrier_app, "state_root", return_value=self.root))
            # program_root redirects logs; resource_root still reads the real catalog.
            self._stack.enter_context(patch.object(carrier_app, "program_root", return_value=self.root))
            self._stack.enter_context(patch.multiple(
                carrier_app, POLL_INTERVAL=0.01, VERIFY_TIMEOUT=1.0,
                RECONNECT_TIMEOUT=1.0, AFTER_SEND_TIMEOUT=1.0,
                REBOOT_DOWN_TIMEOUT=0.3, RESET_LOG_WAIT=0.5, RESET_LOG_SETTLE=0))
            import tkinter as tk
            self.tk = tk
            self.root_window = tk.Tk()
            self.root_window.withdraw()
            self.engine = Engine()
            self.app = Window(self.root_window, self.engine, autoload=self.visible)
            if self.visible:
                self.root_window.title(f"{WINDOW_TITLE} — VIRTUAL iPhone / OFFLINE")
                self.root_window.deiconify()
            return self
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def refresh_view(self):
        view = self.engine.refresh()
        self.app.set_view(view)
        return view

    def install_first_profile(self):
        view = self.refresh_view()
        row = next((r for r in view["rows"]
                    if (r["identifier"], r["version"]) == ("Vodafone_ro", "73.0")), None)
        if row is None:
            raise RuntimeError("expected Vodafone_ro 73.0 absent from virtual catalog")
        with self.engine.callbacks(lambda text: None, lambda prompt, transcript: True):
            return self.engine.bind({"kOne": row["choice"]})

    def reset_sim(self):
        self.refresh_view()
        with self.engine.callbacks(lambda text: None, lambda prompt, transcript: True):
            return self.engine.reset(["kOne"])

    def pump(self, seconds=0.0, done=None):
        deadline = time.monotonic() + max(0, seconds)
        while True:
            self.root_window.update()
            if done is not None and done():
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.005)

    def __exit__(self, *exc):
        try:
            if self.root_window is not None:
                if self.app is not None:
                    self.app.stop_timers(type("Event", (), {"widget": self.root_window})())
                try:
                    self.root_window.destroy()
                except self.tk.TclError:
                    pass  # The manual window may already be closed.
        finally:
            # Never restore the real transport while an application worker
            # from this bench is still running. In that case the process must
            # be restarted before another bench can be used.
            workers = [t for t in threading.enumerate()
                       if t not in self._previous_threads
                       and t.name in ("carrier-worker", "usb-monitor")]
            deadline = time.monotonic() + 5
            while any(worker.is_alive() for worker in workers) and time.monotonic() < deadline:
                # A worker may have queued a confirmation immediately before
                # teardown. Reject it, never auto-approve during cleanup.
                if self.app is not None:
                    while True:
                        try:
                            kind, data = self.app.events.get_nowait()
                        except queue.Empty:
                            break
                        if kind == "ask":
                            _, _, done, answer = data
                            if not done.is_set():
                                answer.append(False)
                                done.set()
                for worker in workers:
                    worker.join(timeout=0.02)
            if any(worker.is_alive() for worker in workers):
                raise RuntimeError("Virtual bench worker still alive; terminate this test process")
            self._stack.close()
            self._tmp.cleanup()
        return False


if __name__ == "__main__":
    with VirtualIPhoneBench(dual_sim=True, visible=True) as bench:
        bench.root_window.mainloop()
