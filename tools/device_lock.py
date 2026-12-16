#!/usr/bin/env python3
"""One cross-process lock for every operation that changes the phone.

The window starts the command line as a child process, so an in-process lock
is not enough: two copies of the program (or the program and a standalone
tool) can otherwise interleave their sends and ledger updates — one publishes
``pending`` while the other restores the older record, and the newer send
loses its protection.  Every supported mutating entry point uses this module,
so the exclusion covers the complete fresh-read / validation / send /
verification / commit sequence.

The lock lives in the application state folder, so it works from the window,
from ``python -m carrier_app`` and from the standalone tools alike.  It is a
same-user lock: it serialises processes that share one state folder.
"""

from __future__ import annotations

import contextlib
import functools
import os
import sys
from pathlib import Path

if __package__:
    from tools.build_selector_ipcc import BuildError, make_private_dir
else:
    from build_selector_ipcc import BuildError, make_private_dir


DEVICE_LOCK_FILE = "device.lock"
_handle: object | None = None


class DeviceBusyError(BuildError):
    """Another copy of the program is already working with this phone."""


def state_root() -> Path:
    """The application state folder, resolved through the application module.

    Resolving through ``carrier_app.state_root`` keeps a single definition of
    the folder and lets tests redirect it.  The import is deliberately late:
    this module is imported by ``carrier_app`` itself.
    """
    try:
        from carrier_app import state_root as app_state_root
    except ImportError:  # running standalone tool from tools/
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from carrier_app import state_root as app_state_root
    return app_state_root()


def device_lock_path() -> Path:
    return state_root() / DEVICE_LOCK_FILE


def _lock_exclusive(handle) -> bool:
    """Take a non-blocking exclusive lock on ``handle``; False when busy."""
    if os.name == "nt":
        import msvcrt

        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    import fcntl

    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _unlock(handle) -> None:
    with contextlib.suppress(OSError):
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def lock_held() -> bool:
    """True while this process holds the device lock."""
    return _handle is not None


def busy_message() -> str:
    return (
        "已有另一个程序副本（窗口或终端命令）正在操作该手机。"
        "请等待其完成再重试：同时运行两个操作可能会破坏防降级保护。手机未被更改"
    )


@contextlib.contextmanager
def device_operation_lock():
    """Hold the device for a whole operation, across processes.

    A second operation is refused before it reads or mutates anything.
    """
    global _handle
    if _handle is not None:
        raise DeviceBusyError(busy_message())
    path = device_lock_path()
    try:
        make_private_dir(path.parent)
        handle = open(path, "a+b")
    except OSError:
        raise BuildError(
            "无法在状态目录中打开锁文件；"
            "安装未开始，手机未被更改") from None
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)
    try:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        if not _lock_exclusive(handle):
            raise DeviceBusyError(busy_message())
        _handle = handle
        try:
            yield
        finally:
            _handle = None
            _unlock(handle)
    finally:
        handle.close()


def serialized_device_operation(function):
    """Run ``function`` under the cross-process device lock."""

    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        with device_operation_lock():
            return function(*args, **kwargs)

    return wrapper
