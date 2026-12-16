#!/usr/bin/env python3
"""Preflight or send one already-verified, exact-build carrier IPCC.

Read-only preflight is separate from the mutating commands.  Installation
requires an explicit ``--execute`` flag and leaves a local one-shot marker so
an uncertain result cannot be retried blindly.  ``switch`` sends once, restarts
once, and verifies; it never retries either operation.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
from datetime import datetime, timezone
import hashlib
import io
import json
import os
import plistlib
import re
import stat
from typing import Callable
import sys
import tempfile
import zipfile
from pathlib import Path
from collections.abc import Iterator

from pymobiledevice3.exceptions import (
    AppInstallError, DeviceNotFoundError, PyMobileDevice3Exception,
)

if __package__:
    from tools.build_selector_ipcc import BuildError, make_private_dir, normalized_selector, verify_apple_signatures
    from tools.device_lock import device_operation_lock
    from tools.read_phone_carrier_state import read_state, scrub
else:
    from build_selector_ipcc import BuildError, make_private_dir, normalized_selector, verify_apple_signatures
    from device_lock import device_operation_lock
    from read_phone_carrier_state import read_state, scrub


DIRECTIONS = ("forward", "revert")

# Reconnection limits (seconds); module-level so offline tests can shorten them.
CONNECT_TIMEOUT = 75
RESTART_CONNECT_TIMEOUT = 90
CONNECT_RETRY_DELAY = 2
VERIFY_POLL_INTERVAL = 3


class PreTransferConnectionError(BuildError):
    """The phone could not be reached before any IPCC transfer began."""


def password_required(exc: BaseException) -> bool:
    """True for a lockdown refusal caused by a locked passcode-protected phone."""
    from pymobiledevice3 import exceptions as pmd3
    classes = tuple(cls for cls in (getattr(pmd3, name, None) for name in
                                    ("PasswordRequiredError", "PasscodeRequiredError")) if cls)
    return bool(classes) and isinstance(exc, classes)


class InstallResultUnknownError(BuildError):
    """The connection failed after the IPCC transfer call had begun."""


class RestartResultUnknownError(BuildError):
    """The diagnostics connection failed after the restart call had begun."""


class InstallRejectedError(BuildError):
    """installation_proxy explicitly answered with an error: nothing was applied."""


class RestartRefusedError(BuildError):
    """The diagnostics service answered the Restart request with a failure."""


INSTALL_ERROR_HINTS = {
    "InstallProhibited": (
        "iPhone 限制禁止安装。请检查：设置 → 屏幕使用时间 → "
        "内容和隐私访问限制 → iTunes Store 与 App Store 购买项目 → 安装 App → "
        "「允许」。如果 iPhone 受组织 (MDM) 管理，则仅组织管理员可解除此限制。"
    ),
}


def _explicit_install_error(exc: BaseException) -> BaseException | None:
    """Find an explicit installd answer anywhere in the exception chain.

    pymobiledevice3 deletes the staging folder in a ``finally`` block, so a
    clear refusal can be wrapped by a later cleanup/connection error.
    An AppInstallError without text means the socket closed: ambiguous.
    """
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, AppInstallError) and str(current).strip():
            return current
        current = current.__cause__ or current.__context__
    return None


def describe_install_error(exc: BaseException) -> str:
    text = str(exc).strip()
    for code, hint in INSTALL_ERROR_HINTS.items():
        if code in text:
            return f"{hint}（iOS 错误代码：{code}）"
    return text


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_manifest(pair: Path) -> dict[str, object]:
    try:
        manifest = json.loads((pair / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BuildError("prepared pair manifest is unavailable") from exc
    if manifest.get("method") not in ("paired-ipcc-outer-selector", "selector-ipcc"):
        raise BuildError("unexpected prepared-package method")
    if manifest.get("selector_fields") != ["IMSI", "ICCID"]:
        raise BuildError("prepared pair is not the reviewed no-GID selector")
    return manifest


def package_path(pair: Path, filename: object) -> Path:
    """Resolve a manifest package name strictly inside the prepared pair folder.

    The manifest is user-supplied input, so a name such as ``../x.ipcc``, an
    absolute path, a nested path, a Windows separator or a symlink must not be
    able to make the tool read (and later send) bytes that live outside the
    audited pair.  The name is therefore a plain file name: exactly one path
    component, no traversal, no links, and the resolved file's parent must be
    the resolved pair folder itself.
    """
    name = filename if isinstance(filename, str) else ""
    if not name or "\x00" in name:
        raise BuildError("prepared pair package name is empty or damaged")
    if name in (".", "..") or name.startswith("~"):
        raise BuildError("prepared pair package name points outside the pair folder")
    separators = {"/", "\\"} | ({os.altsep} if os.altsep else set())
    if any(separator in name for separator in separators):
        raise BuildError("prepared pair package name must be a plain file name")
    try:
        root = pair.resolve(strict=True)
    except OSError as exc:
        raise BuildError("prepared pair folder is unavailable") from exc
    candidate = root / name
    if candidate.is_symlink():
        raise BuildError("prepared pair package must not be a symbolic link")
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise BuildError(f"prepared package is missing: {name}") from exc
    if resolved.parent != root or resolved.name != name:
        raise BuildError("prepared package is outside the pair folder")
    if not resolved.is_file():
        raise BuildError("prepared package is not a regular file")
    return resolved


def inspect_package(pair: Path, direction: str, manifest: dict[str, object]) -> bytes:
    package_entry = package_entry_for(manifest, direction)
    filename = str(package_entry["file"])
    expected_identifier = str(package_entry["bundle_identifier"])
    path = package_path(pair, package_entry.get("file"))
    payload = path.read_bytes()
    if sha256(payload) != package_entry.get("sha256"):
        raise BuildError(f"prepared package digest changed: {filename}")
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise BuildError("prepared package has duplicate ZIP entries")
        if not names or not names[0].startswith("Payload/") or not names[0].endswith(".bundle/"):
            raise BuildError("prepared package has an invalid outer directory")
        root = names[0]
        if any(not name.startswith(root) for name in names):
            raise BuildError("prepared package contains data outside its selector directory")
        if any(part in (".", "..", "") for name in names[1:]
               for part in name[len(root):].rstrip("/").split("/")):
            raise BuildError("prepared package has an unsafe ZIP entry")
        selector = root.removeprefix("Payload/").removesuffix("/")
        if sha256(selector.encode("utf-8")) != manifest.get("selector_sha256"):
            raise BuildError("prepared package selector does not match its manifest")
        info = plistlib.loads(archive.read(root + "Info.plist"))
        files = {name[len(root):]: archive.read(name) for name in names
                 if name.startswith(root) and not name.endswith("/")}
        verify_apple_signatures(files)
    if (info.get("CFBundleIdentifier") != expected_identifier
            or info.get("CFBundleVersion") != package_entry.get("bundle_version")):
        raise BuildError("prepared package has an unexpected carrier identity/version")
    return payload


def check_state(state: dict[str, object], manifest: dict[str, object], direction: str) -> None:
    selector = normalized_selector(str(state.get("imsi", "")), str(state.get("iccid", "")))
    if sha256(selector.encode("utf-8")) != manifest.get("selector_sha256"):
        raise BuildError("connected SIM does not match the prepared private selector")
    if not str(state.get("bundle_identifier", "")).startswith("com.apple."):
        raise BuildError("phone reports an unexpected active carrier bundle")


def version_tuple(value: object) -> tuple[int, ...]:
    """Compare carrier versions such as 73.0, 73.0.1 or 47.5a without crashing.

    Each dot-separated part contributes its leading digits.  A version without
    any leading digit is still rejected, because it cannot be ordered safely.
    """
    parts = []
    for part in str(value if value is not None else "").strip().split("."):
        match = re.match(r"\d+", part)
        if not match:
            break
        parts.append(int(match.group()))
    if not parts:
        raise BuildError(f"运营商配置包版本号不是数字：{value!r}")
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def package_entry_for(manifest: dict[str, object], direction: str) -> dict[str, object]:
    entry = next((p for p in manifest.get("packages", []) if p.get("role") == direction), None)
    if entry is None:
        legacy_file = "vodafone-ro-forward.ipcc" if direction == "forward" else "mts-ru-revert.ipcc"
        entry = next((p for p in manifest.get("packages", []) if p.get("file") == legacy_file), None)
    if not isinstance(entry, dict):
        raise BuildError(f"manifest does not contain a {direction} package")
    return entry


def safe_state(state: dict[str, object]) -> dict[str, object]:
    return {key: state.get(key) for key in (
        "product", "hardware", "version", "build", "bundle_identifier", "bundle_version"
    )}


class _SilentBar:
    """Stand-in for pymobiledevice3.progress.ProgressBar that draws nothing.

    Only installation_proxy's bar is replaced: sys.stderr, logging and every
    other progress bar stay live, so a real diagnostic is never swallowed.
    """

    def __init__(self, *_args: object, **_kwargs: object) -> None:
        self._n = 0.0

    @property
    def n(self) -> float:
        return self._n

    @n.setter
    def n(self, value: float) -> None:
        self._n = float(value)

    def update(self, amount: float = 1) -> None:
        self._n += amount

    def close(self) -> None:
        pass

    def __enter__(self) -> "_SilentBar":
        return self

    def __exit__(self, *_exc: object) -> bool:
        return False


@contextlib.contextmanager
def _without_install_progress_bar() -> Iterator[None]:
    """Hide the "0 %" bar of one installation_proxy install (see send_once)."""
    from pymobiledevice3.services import installation_proxy

    original = installation_proxy.ProgressBar
    installation_proxy.ProgressBar = _SilentBar
    try:
        yield
    finally:
        installation_proxy.ProgressBar = original


async def send_once(payload: bytes, expected_serial: str | None = None) -> None:
    from pymobiledevice3.lockdown import create_using_usbmux
    from pymobiledevice3.services.installation_proxy import InstallationProxyService
    from pymobiledevice3.usbmux import list_devices

    # Applying the first carrier package can briefly remove the phone from
    # usbmux after it has already passed the caller's read-only state check.
    # Retry only this pre-transfer connection phase.  install_from_bytes below
    # is still called exactly once, so an ambiguous completed transfer is never
    # sent again.
    deadline = asyncio.get_running_loop().time() + CONNECT_TIMEOUT
    last_error: BaseException | None = None
    device = None
    while asyncio.get_running_loop().time() < deadline:
        try:
            devices = await asyncio.wait_for(list_devices(), 12)
            usb = [candidate for candidate in devices if candidate.connection_type == "USB"]
            if expected_serial:
                usb = [candidate for candidate in usb if candidate.serial == expected_serial]
            elif len(usb) > 1:
                raise BuildError("检测到多台通过 USB 连接的 iPhone；请仅保留一台")
            if not usb:
                raise DeviceNotFoundError("iPhone temporarily absent from usbmux")
            device = await asyncio.wait_for(
                create_using_usbmux(
                    serial=usb[0].serial,
                    connection_type="USB",
                    autopair=True,
                    pair_timeout=25,
                ),
                35,
            )
            break
        except BuildError:
            raise
        except (PyMobileDevice3Exception, OSError, asyncio.TimeoutError) as exc:
            if password_required(exc):
                # Retrying cannot succeed until the owner unlocks the phone.
                # Report the proven pre-transfer refusal at once, keeping the
                # underlying error as the cause so ROLLBACK can wait for the
                # unlock inside its own 180-second budget.
                raise PreTransferConnectionError(
                    "iPhone 已锁定；尚未发送配置包：" + type(exc).__name__
                ) from exc
            last_error = exc
            await asyncio.sleep(CONNECT_RETRY_DELAY)
    if device is None:
        detail = f"：{type(last_error).__name__}: {last_error}" if last_error else ""
        raise PreTransferConnectionError(
            "发送前 iPhone 未重新出现在 usbmux 中；尚未发送配置包" + detail
        ) from last_error
    transfer_started = False
    transfer_completed = False
    try:
        async with InstallationProxyService(device) as service:
            transfer_started = True
            # pymobiledevice3 draws a rich progress bar for installation_proxy.
            # installd reports PercentComplete for apps, but not for a carrier
            # bundle: the bar stays at "0 %" through a successful install and
            # reads like a hang.  Only that bar object is replaced, so stderr,
            # logging and any real diagnostic stay untouched.  The bar is never
            # the result: the outcome comes from the iPhone journal and the
            # state of the SIM, read after the restart.
            with _without_install_progress_bar():
                await asyncio.wait_for(service.install_from_bytes(payload), 75)
            transfer_completed = True
    except Exception as exc:
        if transfer_completed:
            # install_from_bytes explicitly reported completion; a later
            # service-close error does not make a second transfer necessary.
            return
        explicit = _explicit_install_error(exc)
        if explicit is not None:
            # installd answered with an explicit Error/ErrorDescription.  The
            # package was refused, so there is nothing to reboot or verify.
            raise InstallRejectedError(
                f"iPhone 拒绝了配置包：{describe_install_error(explicit)}"
            ) from exc
        if transfer_started:
            raise InstallResultUnknownError(
                f"开始发送后连接中断：{type(exc).__name__}: {exc}"
            ) from exc
        raise PreTransferConnectionError(
            f"开始发送前安装服务不可用；尚未发送配置包："
            f"{type(exc).__name__}: {exc}"
        ) from exc
    finally:
        with contextlib.suppress(Exception):
            await device.close()


async def restart_once(expected_serial: str | None = None) -> None:
    from pymobiledevice3.lockdown import create_using_usbmux
    from pymobiledevice3.services.diagnostics import DiagnosticsService
    from pymobiledevice3.usbmux import list_devices

    deadline = asyncio.get_running_loop().time() + RESTART_CONNECT_TIMEOUT
    last_error: BaseException | None = None
    device = None
    while asyncio.get_running_loop().time() < deadline:
        try:
            devices = await asyncio.wait_for(list_devices(), 12)
            usb = [candidate for candidate in devices if candidate.connection_type == "USB"]
            if expected_serial:
                usb = [candidate for candidate in usb if candidate.serial == expected_serial]
            elif len(usb) > 1:
                raise BuildError("检测到多台通过 USB 连接的 iPhone；请仅保留一台")
            if not usb:
                raise DeviceNotFoundError("iPhone temporarily absent from usbmux")
            device = await asyncio.wait_for(
                create_using_usbmux(
                    serial=usb[0].serial, connection_type="USB", autopair=False, pair_timeout=15
                ),
                25,
            )
            break
        except BuildError:
            raise
        except (PyMobileDevice3Exception, OSError, asyncio.TimeoutError) as exc:
            last_error = exc
            await asyncio.sleep(CONNECT_RETRY_DELAY)
    if device is None:
        detail = f"：{type(last_error).__name__}: {last_error}" if last_error else ""
        raise PreTransferConnectionError(
            "发送重启命令前 iPhone 未重新出现在 usbmux 中；尚未发送命令" + detail
        ) from last_error
    restart_started = False
    restart_completed = False
    try:
        async with DiagnosticsService(device) as service:
            restart_started = True
            await asyncio.wait_for(service.restart(), 15)
            restart_completed = True
    except Exception as exc:
        if restart_completed:
            return
        if (isinstance(exc, PyMobileDevice3Exception)
                and "failed the restart" in str(exc).casefold()):
            # The phone answered "not Success": it will not reboot by itself.
            raise RestartRefusedError(
                f"iPhone 拒绝按命令重启：{exc}"
            ) from exc
        if restart_started:
            raise RestartResultUnknownError(
                f"发送重启命令后连接已关闭：{type(exc).__name__}: {exc}"
            ) from exc
        raise PreTransferConnectionError(
            f"发送重启命令前重启服务不可用：{type(exc).__name__}: {exc}"
        ) from exc
    finally:
        with contextlib.suppress(Exception):
            await device.close()


async def wait_for_verified_state(
    args: argparse.Namespace,
    manifest: dict[str, object],
    desired_identifier: str,
    desired_version: str,
    expected_serial: str | None = None,
    clock: Callable[[], float] | None = None,
) -> dict[str, object] | None:
    from pymobiledevice3.usbmux import list_devices

    if not expected_serial:
        return None
    loop = asyncio.get_running_loop()
    # Clock is injectable so tests control time without depending on host load;
    # defaults to the running event loop clock.
    now = clock or loop.time
    deadline = now() + args.verify_timeout
    disconnected = False
    while now() < deadline:
        try:
            remaining = deadline - now()
            devices = await asyncio.wait_for(list_devices(), min(10, remaining))
            present = any(getattr(device, "connection_type", "") == "USB"
                          and str(getattr(device, "serial", "")) == expected_serial for device in devices)
            if not present:
                disconnected = True
            elif disconnected:
                remaining = deadline - now()
                if remaining <= 0:
                    break
                state = await asyncio.wait_for(read_state(args.slot), min(20, remaining))
                if str(state.get("udid", "")) == expected_serial:
                    check_state(state, manifest, args.direction)
                    if (state.get("bundle_identifier") == desired_identifier
                            and version_tuple(state.get("bundle_version")) >= version_tuple(desired_version)):
                        return state
        except (BuildError, OSError, asyncio.TimeoutError, RuntimeError, PyMobileDevice3Exception):
            pass
        await asyncio.sleep(min(VERIFY_POLL_INTERVAL, max(0, deadline - now())))
    return None


def auxiliary_receipt(path: Path, receipt: dict[str, object]) -> str | None:
    """Best-effort operational receipt; returns the failure text, never raises.

    The switch log lives next to the markers, not in the binding folder.  If the
    state folder runs out of space, that must not stop the authoritative
    publication of what the phone reported: an unused receipt is a diagnostic
    loss, a lost ``bound`` record is a safety loss.  The caller reports the
    failure in its own words instead of letting an OSError escape after the
    phone was already changed.
    """
    try:
        write_receipt(path, receipt)
    except OSError as exc:
        return scrub(exc) or "写入失败"
    return None


def write_receipt(path: Path, receipt: dict[str, object]) -> None:
    data = json.dumps(receipt, indent=2, sort_keys=True) + "\n"
    fd, name = tempfile.mkstemp(prefix=".receipt-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(name)


def app_module():
    """The application module: one implementation of the binding rules.

    The import is deliberately late.  ``carrier_app`` imports this module, so a
    module-level import would be circular, and a direct-script run would then
    load a second copy of the helper.  The import goes through the repository
    root, the same way ``tools/device_lock.py`` resolves the state folder.
    """
    try:
        import carrier_app
    except ImportError:  # running standalone script from tools/
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        import carrier_app
    return carrier_app


async def run(args: argparse.Namespace) -> int:
    """Preflight reads freely; a mutating run reserves the phone first.

    The reservation is taken before any planning state is read and held until
    the final state is published, so a standalone ``--execute`` cannot run
    beside a window operation that already holds the phone.
    """
    if not args.execute:
        return await _run(args)
    with device_operation_lock():
        return await _run(args)


async def _run(args: argparse.Namespace) -> int:
    pair = args.pair.resolve()
    state_dir = (args.state_dir or pair).resolve()
    make_private_dir(state_dir)
    os.chmod(state_dir, stat.S_IRWXU)
    manifest = load_manifest(pair)
    # Validate every package present before considering an install.
    inspect_package(pair, "forward", manifest)
    if any(package.get("role") == "revert" for package in manifest.get("packages", [])):
        inspect_package(pair, "revert", manifest)
    payload = inspect_package(pair, args.direction, manifest)
    state = await read_state(args.slot)
    check_state(state, manifest, args.direction)
    entry = package_entry_for(manifest, args.direction)
    desired_identifier = str(entry["bundle_identifier"])
    desired_version = str(entry["bundle_version"])

    print(
        "Preflight passed: matching private SIM selector and verified Apple-signed package."
    )
    if args.command == "preflight":
        print("Read-only preflight complete; no install or reboot attempted.")
        return 0
    # This standalone write path must obey the same install policy as the
    # interactive/GUI workers. Read-only preflight remains available.
    app = app_module()
    app.require_supported_ios(state)
    app._require_manifest_target(manifest, state, required=True)
    app.require_profile_installable({
        'label': f"{desired_identifier.removeprefix('com.apple.')} {desired_version}",
        'channel': manifest.get('channel', 'stable'),
        'catalog_build': manifest.get('catalog_build', ''),
        'static_only': manifest.get('static_only', False),
    }, state)
    marker_suffix = "switch-sent" if args.command == "switch" else "sent"
    marker_material = {
        "selector": manifest.get("selector_sha256"),
        "target": manifest.get("target"),
        "packages": [
            {key: package.get(key) for key in ("role", "bundle_identifier", "bundle_version", "sha256")}
            for package in manifest.get("packages", [])
        ],
    }
    pair_key = sha256(json.dumps(marker_material, sort_keys=True).encode())[:16]
    marker = state_dir / f".{pair_key}-{args.direction}-{marker_suffix}.once"
    label = f"{desired_identifier.removeprefix('com.apple.')} {desired_version}"
    # The already-active shortcut is a no-op, but it must not destroy evidence:
    # when the previous attempt is still unresolved the one-shot marker stays on
    # disk and only the pending record plus a confirmed reset can resolve it.
    # Live equality never resolves an attempt, so it cannot clear the marker.
    unresolved = app.has_unresolved_attempt(state)
    if (state.get("bundle_identifier") == desired_identifier
            and version_tuple(state.get("bundle_version")) >= version_tuple(desired_version)):
        if args.command == "switch" and not unresolved:
            marker.unlink(missing_ok=True)
        print(f"Already active: {desired_identifier} {state.get('bundle_version')}; no install or reboot attempted.")
        if unresolved:
            print("Previous attempt is unresolved: the one-shot marker and the pending record are kept.")
            print("Check the phone (menu item 4) and, if needed, run a confirmed reset (menu item 3).")
        return 0
    if not args.execute:
        raise BuildError("installation requires the explicit --execute flag")

    if marker.exists():
        raise BuildError("one-shot marker already exists; inspect phone state before any retry")
    # Same authoritative rules as the menu: the downgrade guard runs before the
    # marker and before the first byte, and the pre-send binding record is
    # required — an unpersisted state must stop the send, not be ignored.
    previous_binding = app.load_binding(state)
    # An unresolved attempt blocks this entry point too, for every direction:
    # a revert package must not become an accidental way around the gate.
    app.refuse_unresolved_attempt(state, label)
    if args.direction == "forward":
        app.refuse_downgrade_over_own_package(
            state, desired_identifier, desired_version, label)
    app.save_binding(
        state, app.BINDING_PENDING,
        identity={"bundle_identifier": desired_identifier, "bundle_version": desired_version},
        live_before=app._protected_predecessor(previous_binding, state, state),
        reason=f"standalone-{args.command}", required=True)
    # Re-read immediately before the only transfer: a build/SIM change after
    # preflight must abort, not send an old pair.
    try:
        current = await read_state(args.slot)
        app._require_same_device(state, current)
        app.require_supported_ios(current)
        app._require_manifest_target(manifest, current, required=True)
        app.require_profile_installable({
            'label': f"{desired_identifier.removeprefix('com.apple.')} {desired_version}",
            'channel': manifest.get('channel', 'stable'),
            'catalog_build': manifest.get('catalog_build', ''),
            'static_only': manifest.get('static_only', False),
        }, current)
        check_state(current, manifest, args.direction)
        state = current
        marker.write_text("One IPCC send attempted; do not retry blindly.\n", encoding="utf-8")
        os.chmod(marker, stat.S_IRUSR | stat.S_IWUSR)
    except BaseException:
        # Nothing reached the phone in this block; do not leave a false pending
        # attempt that would block every later operation.
        with contextlib.suppress(OSError):
            marker.unlink(missing_ok=True)
        app.restore_binding(state, previous_binding)
        raise
    try:
        await send_once(payload, expected_serial=str(state.get("udid", "")) or None)
    except (InstallRejectedError, PreTransferConnectionError):
        # Refused before any byte reached the phone: the pre-send record is
        # rolled back.  An unknown outcome keeps it "pending" on purpose.
        marker.unlink(missing_ok=True)
        app.restore_binding(state, previous_binding)
        raise
    if args.command == "install":
        print("Installation proxy reported completion. No reboot was requested; reboot the phone manually once.")
        return 0

    receipt_path = state_dir / f"{pair_key}-{args.direction}-switch-result.json"
    receipt = {
        "operation": "paired-ipcc-switch",
        "direction": args.direction,
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "before": safe_state(state),
        "desired": {"bundle_identifier": desired_identifier, "bundle_version": desired_version},
        "phase": "install_complete",
        "identifiers_recorded": False,
    }
    # From here on the package has reached the phone: every diagnostic write is
    # best-effort, because an auxiliary receipt must never decide whether the
    # observed profile becomes durable.
    receipt_problem = auxiliary_receipt(receipt_path, receipt)
    print("Installation proxy reported completion. Requesting one normal restart...")
    await restart_once(expected_serial=str(state.get("udid", "")) or None)
    receipt["phase"] = "restart_requested"
    receipt_problem = auxiliary_receipt(receipt_path, receipt) or receipt_problem
    print("Waiting for the same phone and carrier state after reboot...")
    after = await wait_for_verified_state(args, manifest, desired_identifier, desired_version,
                                          expected_serial=str(state.get("udid", "")) or None)
    if after is None:
        receipt["phase"] = "unconfirmed_after_restart"
        receipt["finished_utc"] = datetime.now(timezone.utc).isoformat()
        receipt_problem = auxiliary_receipt(receipt_path, receipt) or receipt_problem
        print("UNCONFIRMED: no second install or restart was sent. Unlock the phone and run preflight.")
        if receipt_problem:
            print(f"警告：未能保存服务回执（{receipt_problem}）；手机已被更改。")
        return 3
    receipt["phase"] = "verified"
    receipt["after"] = safe_state(after)
    receipt["finished_utc"] = datetime.now(timezone.utc).isoformat()
    receipt_problem = auxiliary_receipt(receipt_path, receipt) or receipt_problem
    # The observed profile iOS reports is the only evidence behind a "bound"
    # record.  It is required: a silently lost write would leave the ledger on
    # the declared version and weaken the next downgrade guard.
    # The observation is made durable before the BOUND publication: if that
    # write fails, the next guard still knows which profile the phone reported.
    # Both authoritative writes are attempted independently: a failure of the
    # receipt must not discard an observation the phone actually reported, and a
    # failure of the binding record must not hide the receipt that still carries
    # the threshold.  Only a fully persisted pair is a success.
    evidence_problem = None
    try:
        app.record_verified_evidence(after, after)
    except app.BuildError as exc:
        evidence_problem = str(exc)
    bound_problem = None
    try:
        app.save_binding(after, app.BINDING_BOUND, identity=after,
                         reason="install-verified", required=True, after_send=True)
    except app.BuildError as exc:
        bound_problem = str(exc)
    if bound_problem is None:
        app.discard_verified_evidence(after)
    print(f"Verified after reboot: {desired_identifier} {after.get('bundle_version')}.")
    if evidence_problem is None and bound_problem is None:
        marker.unlink(missing_ok=True)
        if receipt_problem:
            # The authoritative records are durable; only the switch log is missing.
            print("警告：未能保存服务回执"
                  f"（{receipt_problem}）。手机已被更改，绑定记录已保存；"
                  "无需重复发送。")
        return 0
    # Post-send failure: never report success, never claim the phone is
    # untouched, and keep the marker so the next run cannot resend blindly.
    print("警告：iPhone 已被更改——重启后其显示为 "
          f"{desired_identifier} {after.get('bundle_version')}，但本地记录"
          "未能完整保存。")
    # Each combination says exactly what is durable, so the user is never told
    # to reset when protection survived, and never told the SIM is free when
    # nothing proves the outcome.
    if bound_problem is not None and evidence_problem is not None:
        print("  绑定记录与校验回执均未保存：本次安装结果缺乏任何凭证，"
              "因此下次对该 SIM 卡的安装将被视为未经许可。"
              "请检查配置文件（preflight）并执行已确认的重置（菜单第 3 项）。")
    elif bound_problem is not None:
        print("  无绑定记录，但校验回执已保存：观测到的配置文件 "
              f"{after.get('bundle_identifier')} {after.get('bundle_version')} "
              "已受保护——无法向此 SIM 卡安装更旧版本。无需重置；"
              "绑定记录将在下次已确认校验时自动恢复。")
    elif evidence_problem is not None:
        print("  绑定记录已保存：配置包已绑定至此 SIM 卡，防降级保护已生效。"
              "校验回执仅为备用确认，其缺失本身不需要重置。")
    # Neutral causes only: the lower-level messages carry generic advice written
    # for the case where nothing was saved, and repeating it here would
    # contradict the summary above when the other record did survive.
    if bound_problem is not None:
        print("  原因：绑定记录未写入或回读时不一致。")
    if evidence_problem is not None:
        print("  原因：校验回执未写入或回读时不一致。")
    if receipt_problem:
        print(f"  服务回执同样未保存（{receipt_problem}）。")
    print("请勿重复发送；请先检查手机状态。")
    return 3


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument(
        "--pair", type=Path, default=Path(".private/24B119-no-gid-pair"),
        help="prepared owner-only forward/revert directory",
    )
    result.add_argument("--slot", help="Slot value when more than one line is active")
    result.add_argument("--state-dir", type=Path, help="persistent owner-only markers and receipts")
    sub = result.add_subparsers(dest="command", required=True)
    preflight = sub.add_parser("preflight", help="read-only package and phone checks")
    preflight.add_argument("direction", choices=DIRECTIONS)
    # run() checks --execute to decide whether to reserve the phone; preflight
    # is read-only and must not abort on a missing attribute.
    preflight.set_defaults(execute=False)
    install = sub.add_parser("install", help="send exactly one package; never reboots")
    install.add_argument("direction", choices=DIRECTIONS)
    install.add_argument("--execute", action="store_true")
    switch = sub.add_parser("switch", help="send once, restart once, and verify without retry")
    switch.add_argument("direction", choices=DIRECTIONS)
    switch.add_argument("--execute", action="store_true")
    switch.add_argument("--verify-timeout", type=int, default=180, choices=range(60, 301))
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return asyncio.run(run(args))
    except (BuildError, OSError, zipfile.BadZipFile, asyncio.TimeoutError, PyMobileDevice3Exception) as exc:
        print(f"error: {scrub(exc)}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
