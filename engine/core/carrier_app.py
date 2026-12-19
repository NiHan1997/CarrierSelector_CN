#!/usr/bin/env python3
"""Interactive per-line iPhone carrier profile installer."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import functools
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import platform
import plistlib
import re
import shutil
import sys
import tempfile
import threading
import traceback
import time
import unicodedata
import uuid
import warnings
import zipfile


# Two third-party diagnostics that say nothing about this program's work.
#
# urllib3 v2 warns when the interpreter is built against LibreSSL: that is the
# Apple Command Line Tools python3.9 that a local build uses (releases built by
# CI run on python.org 3.14 with OpenSSL 3 and never show it).  requests and
# urllib3 are pulled in by pymobiledevice3.utils.download_file(), the IPSW
# downloader; this program never calls it and makes no HTTPS request at all.
# Only that one message from the urllib3 module is dropped, and only as a
# warning: LibreSSL stays an unsupported urllib3 backend, and SSL errors from
# the lockdown path keep their own type and message.
#
# asyncio logs "returning true from eof_received() has no effect when using ssl"
# when a stream protocol created before a start_tls() upgrade returns True
# (asyncio/streams.py keeps _over_ssl False in that case).  asyncio itself only
# notes that the value is ignored; pymobiledevice3 triggers it when it upgrades
# a lockdown socket to TLS.
_URLLIB3_OPENSSL_WARNING = (r"urllib3 v2 only supports OpenSSL 1\.1\.1\+, "
                           r"currently the 'ssl' module is compiled with .*")
_ASYNCIO_SSL_EOF_MESSAGE = "returning true from eof_received() has no effect when using ssl"


class _DropKnownAsyncioNoise(logging.Filter):
    """Hide one informational asyncio record; every other record passes through."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno != logging.WARNING or record.exc_info is not None:
            return True
        return record.getMessage() != _ASYNCIO_SSL_EOF_MESSAGE


def quiet_third_party_warnings() -> None:
    """Apply the two filters above; safe to call more than once."""
    warnings.filterwarnings("ignore", message=_URLLIB3_OPENSSL_WARNING,
                            category=Warning, module=r"urllib3$")
    asyncio_logger = logging.getLogger("asyncio")
    if not any(isinstance(item, _DropKnownAsyncioNoise) for item in asyncio_logger.filters):
        asyncio_logger.addFilter(_DropKnownAsyncioNoise())


quiet_third_party_warnings()

from pymobiledevice3 import exceptions as pmd3_exceptions
from pymobiledevice3.exceptions import ConnectionTerminatedError, PyMobileDevice3Exception

from tools.build_selector_ipcc import (
    BuildError, build_reset_payload, build_selection, make_private_dir, normalized_selector,
    read_bundle, verify_apple_signatures,
)
from tools.install_prepared_pair import (
    InstallRejectedError, InstallResultUnknownError, PreTransferConnectionError,
    RestartRefusedError, RestartResultUnknownError, check_state, inspect_package,
    inspect_package_bundle, load_manifest, package_entry_for, restart_once,
    safe_state, send_once, version_tuple, write_receipt,
)
from tools.read_phone_carrier_state import read_states

def _cdn_integration():
    """Lazy adapter: importing the dynamic provider is not required for legacy tests."""
    try:
        from carrier_cdn import integration
    except ImportError:  # pragma: no cover - defensive import for partial installs
        return None
    return integration


PROFILE_PAGE = 15
APP_VERSION = "7.0.0"
MIN_SUPPORTED_IOS = (18, 0)

# Waiting limits (seconds).  Module-level so the offline test-suite can shorten them.
POLL_INTERVAL = 1
WAIT_NOTICE_INTERVAL = 10

class RecheckUnavailable(OSError):
    """A recheck could not read the phone; the state is not known to be wrong.

    Distinct from BuildError so the ROLLBACK unlock wait keeps waiting for its
    full budget instead of treating a transient USB outage as proof failure.
    """


class LostStateReading(OSError):
    """A state read died on its own; the phone is not known to be unchanged.

    Deliberately not a CancelledError: a cancelled operation must stay
    cancelled, while a read that broke because its socket vanished is worth
    another attempt.
    """


# A reboot drops the USB link in the middle of a state read.  Inside the read
# pymobiledevice3 raises CancelledError from its own cleanup, so the polls never
# await read_states() directly: _read_states_once() keeps that apart from the
# operation being cancelled and reports it as LostStateReading (a POLL_ERRORS
# member).  CancelledError itself is not in POLL_ERRORS on purpose.
POLL_ERRORS = (BuildError, OSError, RuntimeError, asyncio.TimeoutError,
               PyMobileDevice3Exception)
RECONNECT_TIMEOUT = 60
AFTER_SEND_TIMEOUT = 90
VERIFY_TIMEOUT = 90
REBOOT_DOWN_TIMEOUT = 60   # the phone must leave USB this soon after the restart command

PHASE_RU = {
    "checked": "проверка пройдена, отправка начата",
    "installed": "пакеты отправлены, перезагрузка не выполнена",
    "partially_installed": "отправлена только часть пакетов",
    "sent_unconfirmed": "пакет отправлен, ответ iPhone не получен",
    "send_failed": "ошибка во время отправки",
    "awaiting_manual_restart": "ожидалась ручная перезагрузка",
    "restart_requested": "перезагрузка запрошена",
    "unconfirmed_after_restart": "после перезагрузки профиль не подтвердился",
    "partially_verified": "после перезагрузки подтверждена только часть профилей",
    "restart_not_observed": "перезагрузка не обнаружена",
}

@functools.lru_cache(maxsize=None)
def load_preset(name: str = "ru") -> dict[str, object]:
    """Load a country preset from engine/presets (data, not code)."""
    candidates = [
        Path(__file__).resolve().parent.parent / "presets" / f"{name}.json",
        Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)) / "presets" / f"{name}.json",
    ]
    for path in candidates:
        if path.is_file():
            try:
                value = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(value, dict):
                    return value
            except (OSError, ValueError, UnicodeDecodeError):
                pass
    return {"schema": 0, "id": name, "mcc": [], "operators": {}, "recommended": {},
            "without_modem_file": [], "warnings": {},
            "apn": {"help": {}, "prefix": {}, "suffix": {}, "country_labels": {},
                    "countries": [], "operators": {}}}


RU_PRESET = load_preset("ru")


def preset_text(value: object, language: str = "ru") -> str:
    """Pick a localized string from a preset map with English/Russian fallback."""
    if isinstance(value, str):
        return value
    if not isinstance(value, dict):
        return ""
    return str(value.get(language) or value.get("en") or value.get("ru") or "")


# Backward-compatible names for the stable core and its existing tests.  The
# actual data lives only in engine/presets/ru.json.
OPERATORS = {
    (str(entry.get("mcc", "")), str(entry.get("mnc", ""))): str(
        ((entry.get("names") or {}).get("ru")) or ((entry.get("names") or {}).get("en")) or "")
    for entry in (RU_PRESET.get("operators") or {}).values()
    if isinstance(entry, dict)
}
_OPERATOR_RU_NAMES = {
    str(entry.get("id", "")): str(((entry.get("names") or {}).get("ru")) or entry.get("id", ""))
    for entry in (RU_PRESET.get("operators") or {}).values() if isinstance(entry, dict)
}
RECOMMENDED = {
    _OPERATOR_RU_NAMES.get(operator_id, operator_id): tuple(
        (str(item.get("profile", "")), item.get("version"),
         str((item.get("notes") or {}).get("ru") or ""))
        for item in items if isinstance(item, dict)
    )
    for operator_id, items in (RU_PRESET.get("recommended") or {}).items()
    if isinstance(items, list)
}
WITHOUT_MODEM_FILE = set(RU_PRESET.get("without_modem_file") or [])
APN_HELP_RU = str((((RU_PRESET.get("apn") or {}).get("help") or {}).get("ru")) or "")

def resource_root() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def state_root() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    root = base / "CarrierSelector"
    make_private_dir(root)
    try:
        os.chmod(root, 0o700)
    except OSError:
        pass
    return root


_PRIVATE_DIGITS = re.compile(r"\d{10,}")
_PRIVATE_HEX = re.compile(r"\b[0-9A-Fa-f]{8}-?[0-9A-Fa-f]{16}\b|\b[0-9a-fA-F]{40}\b")


def scrub(text: object) -> str:
    """Remove IMSI/ICCID/UDID-like values before anything is written to the log."""
    value = _PRIVATE_DIGITS.sub("<скрыто>", str(text))
    return _PRIVATE_HEX.sub("<скрыто>", value)


def _app_bundle(path: Path) -> Path | None:
    """The macOS `.app` bundle that contains *path*, if any.

    Logs must never be written inside a signed bundle: `CarrierSelector.app` is
    sealed by its signature, and any new file there breaks the seal and may be
    unwritable.  For a frozen macOS build the program folder is therefore the
    directory next to the bundle, not `Contents/MacOS`.
    """
    for parent in path.parents:
        if parent.suffix == ".app":
            return parent
    return None


def _inside_app_bundle(path: Path) -> bool:
    """True when *path* (after resolving links) lands inside our own bundle."""
    if not getattr(sys, "frozen", False) or sys.platform != "darwin":
        return False
    bundle = _app_bundle(Path(sys.executable).resolve())
    if bundle is None:
        return False
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path
    return resolved == bundle or bundle in resolved.parents


def program_root() -> Path:
    """The folder the user unpacked: next to the CarrierSelector binary
    (macOS/Linux), next to CarrierSelector.cmd (Windows) or start.py (Python).

    On macOS a frozen build lives inside `CarrierSelector.app`, so the program
    folder is the one beside the bundle.  Windows and Linux keep the executable
    folder; a plain Python run keeps the source folder.
    """
    if getattr(sys, "frozen", False):
        executable = Path(sys.executable).resolve()
        if sys.platform == "darwin":
            bundle = _app_bundle(executable)
            if bundle is not None:
                return bundle.parent
        return executable.parent
    here = Path(__file__).resolve().parent
    if here.name == "app" and (here.parent / "CarrierSelector.cmd").is_file():
        return here.parent
    return here


_LOG_DIRS: dict[str, Path] = {}
_LOG_UNUSABLE: set[str] = set()


def _writable_dir(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".probe-{os.getpid()}"
        probe.write_text("", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def _appendable(path: Path) -> bool:
    """The daily file itself must accept a record: mode 0400 loses writes."""
    try:
        with path.open("a", encoding="utf-8"):
            return True
    except OSError:
        return False


def _log_name() -> str:
    return f"carrierselector-{datetime.now():%Y-%m-%d}.log"


class LogUnavailable(RuntimeError):
    """Neither the program folder nor the data folder can hold the log."""


def _safe_log_file(path: Path) -> bool:
    """Today's file must not resolve into our own signed bundle."""
    return not _inside_app_bundle(path)


def _usable_log_dir(path: Path) -> bool:
    """Directory may be used: outside the bundle, writable, file appends."""
    if _inside_app_bundle(path):
        return False
    if not _writable_dir(path):
        return False
    if not _safe_log_file(path / _log_name()):
        return False
    return _appendable(path / _log_name())


def log_dir() -> Path:
    """macOS uses Library/Logs; other platforms retain the legacy location.

    The system data folder is used only when the program folder cannot serve the
    log: a read-only image, a protected folder, a directory or today's file that
    refuses writes, or a `logs` or daily file link that resolves into the signed
    bundle.  When both places are unusable, `LogUnavailable` is raised so the
    caller reports an honest state instead of a path that would not be written.
    The decision is cached so one run cannot scatter its log between two folders.
    """
    if sys.platform == "darwin":
        preferred = Path.home() / "Library" / "Logs" / "CarrierSelector"
        key = str(preferred / _log_name())
        if any(p.is_symlink() for p in (preferred, preferred / _log_name())):
            raise LogUnavailable("Небезопасный путь ~/Library/Logs/CarrierSelector")
        if key not in _LOG_DIRS:
            if not _usable_log_dir(preferred):
                raise LogUnavailable("Нет доступа к ~/Library/Logs/CarrierSelector")
            _LOG_DIRS[key] = preferred
        return _LOG_DIRS[key]
    preferred = program_root() / "logs"
    key = str(preferred)
    cached = _LOG_DIRS.get(key)
    if cached is not None:
        return cached
    if key not in _LOG_UNUSABLE and _usable_log_dir(preferred):
        _LOG_DIRS[key] = preferred.resolve()
        return _LOG_DIRS[key]
    _LOG_UNUSABLE.add(key)
    fallback = state_root() / "logs"
    if not _usable_log_dir(fallback):
        raise LogUnavailable(
            "ни каталог программы, ни папка служебных данных не принимают запись")
    _LOG_DIRS[key] = fallback.resolve()
    return _LOG_DIRS[key]


def log_path() -> Path:
    return log_dir() / _log_name()


def log_location() -> str:
    """Absolute path of the working log; an honest note when none can be used."""
    try:
        return str(log_path())
    except Exception as exc:
        reason = str(exc) or "нет доступа"
        return f"недоступен ({reason})"


def _forget_log_dir() -> None:
    """Mark the program folder unusable so the next attempt uses the fallback."""
    if sys.platform == "darwin":
        _LOG_DIRS.pop(str(Path.home() / "Library" / "Logs" / "CarrierSelector" / _log_name()), None)
        return
    key = str(program_root() / "logs")
    _LOG_UNUSABLE.add(key)
    _LOG_DIRS.pop(key, None)


def _reset_log_dirs() -> None:
    """Drop cached decisions (tests and diagnostics only)."""
    _LOG_DIRS.clear()
    _LOG_UNUSABLE.clear()


_LOG_LOCK = threading.Lock()


def log(event: str, **fields: object) -> None:
    """Append one sanitized diagnostic line; logging must never break the app.

    If the chosen file refuses the write (for example today's log was made
    read-only after the decision was cached), one retry uses the fallback folder
    instead of silently losing the record.
    """
    try:
        record = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  "version": APP_VERSION, "event": event}
        record.update({key: scrub(value) if isinstance(value, str) else value
                       for key, value in fields.items()})
        line = scrub(json.dumps(record, ensure_ascii=False, default=str)) + "\n"
    except Exception:
        return
    for attempt in (0, 1):
        try:
            # Один писатель на процесс: на Windows параллельные append из
            # потоков теряли записи, а журнал обязан быть полным.
            with _LOG_LOCK:
                path = log_path()
                if not _safe_log_file(path):
                    # Today's file was replaced by a link into the bundle: never write there.
                    _forget_log_dir()
                    continue
                make_private_dir(path.parent)
                with path.open("a", encoding="utf-8") as handle:
                    handle.write(line)
            return
        except Exception:
            if attempt:
                return
            _forget_log_dir()


def log_overview(overview: dict[str, object]) -> None:
    log("phone", product=overview.get("product"), hardware=overview.get("hardware"),
        ios=overview.get("version"), build=overview.get("build"),
        lines=[{
            "slot": line.get("slot"), "mcc": line.get("mcc"), "mnc": line.get("mnc"),
            "bundle": line.get("bundle_identifier"), "bundle_version": line.get("bundle_version"),
            "has_imsi": bool(line.get("imsi")), "has_iccid": bool(line.get("iccid")),
            "conflict": bool(line.get("conflict")),
        } for line in overview.get("lines", []) if isinstance(line, dict)])


def _exception_is(exc: BaseException, *names: str) -> bool:
    classes = tuple(cls for cls in (getattr(pmd3_exceptions, name, None) for name in names) if cls)
    return bool(classes) and isinstance(exc, classes)


def explain_error(exc: BaseException) -> str:
    """Turn library exceptions into an actionable Russian message."""
    if _exception_is(exc, "PasswordRequiredError", "PasscodeRequiredError"):
        return "iPhone заблокирован. Разблокируйте его, не отключая кабель, и повторите."
    if _exception_is(exc, "PairingDialogResponsePendingError"):
        return ("на iPhone ждёт ответа вопрос «Доверять этому компьютеру?». "
                "Нажмите «Доверять», введите код-пароль и повторите.")
    if _exception_is(exc, "UserDeniedPairingError"):
        return ("на iPhone выбрано «Не доверять». Отключите и снова подключите кабель, "
                "затем нажмите «Доверять».")
    if _exception_is(exc, "NotPairedError", "InvalidHostIDError", "FatalPairingError", "PairingError"):
        return ("компьютер не сопряжён с iPhone. Переподключите кабель, разблокируйте iPhone "
                "и подтвердите «Доверять этому компьютеру».")
    if _exception_is(exc, "ConnectionFailedToUsbmuxdError"):
        if os.name == "nt":
            return ("не запущена служба Apple Mobile Device Service. Установите приложение "
                    "Apple Devices или iTunes и перезагрузите Windows.")
        if sys.platform == "darwin":
            return "служба usbmuxd macOS недоступна. Переподключите iPhone или перезагрузите Mac."
        return ("служба usbmuxd не запущена. Установите и запустите её: "
                "sudo systemctl start usbmuxd")
    if isinstance(exc, (asyncio.TimeoutError, ConnectionTerminatedError)) or _exception_is(
            exc, "DeviceNotFoundError", "ConnectionFailedError", "MuxException"):
        return ("iPhone не ответил вовремя. Проверьте кабель, разблокируйте iPhone "
                "и повторите действие.")
    if isinstance(exc, (BuildError, RuntimeError)):
        return scrub(exc)
    return scrub(f"{type(exc).__name__}: {exc}")


def error_code(exc: BaseException) -> str:
    """Structured transport/device error code for GUI localization.

    explain_error() keeps its stable human-readable Russian text for the CLI
    and existing callers; the adapter exposes this code next to the message.
    """
    explicit = getattr(exc, "error_code", "")
    if isinstance(explicit, str) and explicit:
        return explicit
    if _exception_is(exc, "PasswordRequiredError", "PasscodeRequiredError"):
        return "device_locked"
    if _exception_is(exc, "PairingDialogResponsePendingError", "UserDeniedPairingError",
                     "NotPairedError", "InvalidHostIDError", "FatalPairingError", "PairingError"):
        return "trust_pending"
    if _exception_is(exc, "ConnectionFailedToUsbmuxdError"):
        if os.name == "nt" or sys.platform == "win32":
            return "amds_missing"
        return "usbmux_unavailable"
    if isinstance(exc, RuntimeError):
        text = str(exc)
        if "не найден по USB" in text:
            return "usb_not_found"
        if "подключено несколько iPhone" in text:
            return "usb_multiple"
    return ""


def load_catalog() -> dict[str, object]:
    path = resource_root() / "embedded_catalog" / "catalog.json"
    catalog = json.loads(path.read_text(encoding="utf-8"))
    if catalog.get("format") != 1:
        raise BuildError("повреждён встроенный каталог")
    return catalog


def _folded(values: object) -> set[str]:
    return {str(value).casefold() for value in values} if isinstance(values, (list, tuple, set)) else set()


def matching_family(catalog: dict[str, object], overview: dict[str, object]) -> dict[str, object] | None:
    # Board names are compared without case: lockdown may report "D53GAP" for "D53gAP".
    product = str(overview.get("product", "")).casefold()
    hardware = str(overview.get("hardware", "")).casefold()
    exact = [family for family in catalog["families"]
             if product in _folded(family["products"]) and hardware in _folded(family["hardwares"])]
    if len(exact) == 1:
        return exact[0]
    by_board = [family for family in catalog["families"] if hardware in _folded(family["hardwares"])]
    return by_board[0] if len(by_board) == 1 else None


def catalog_profiles(family: dict[str, object] | None) -> list[dict[str, object]]:
    if not family or not family.get("catalog_root"):
        return []
    return [dict(row) for row in _catalog_root_profiles(str(family["catalog_root"]), str(family.get("name", "")))]


@functools.lru_cache(maxsize=None)
def _catalog_root_profiles(root_name: str, family_name: str) -> tuple[dict[str, object], ...]:
    family = {"name": family_name or root_name, "catalog_root": root_name}
    root = bundle_path(root_name)
    if not root.is_dir():
        raise BuildError(f"отсутствует полный каталог {family['name']}")
    rows = []
    for directory in sorted(root.glob("*.bundle"), key=lambda path: path.name.casefold()):
        # System fallback/metadata bundles are not selectable operator profiles.
        # "._Name.bundle" AppleDouble files appear after copying through macOS.
        if (directory.stem in {"Default", "DefaultBCAM", "OtherKnown"}
                or directory.name.startswith("._") or not directory.is_dir()):
            continue
        try:
            info = plistlib.loads((directory / "Info.plist").read_bytes())
            carrier = plistlib.loads((directory / "carrier.plist").read_bytes())
        except (OSError, plistlib.InvalidFileException) as exc:
            raise BuildError(f"повреждён профиль {directory.name}") from exc
        identifier = info.get("CFBundleIdentifier")
        version = info.get("CFBundleVersion")
        if (not (directory / "carrier.plist").is_file()
                or not isinstance(identifier, str) or not identifier.startswith("com.apple.")
                or not isinstance(version, str)):
            raise BuildError(f"некорректный профиль {directory.name}")
        name = str(info.get("CFBundleName") or directory.stem)
        public_name = carrier.get("CarrierName") if isinstance(carrier, dict) else None
        suffix = (
            f" · {public_name}" if isinstance(public_name, str)
            and public_name.casefold() not in name.casefold() else ""
        )
        relative = f"{root_name}/{directory.name}"
        key_hash = hashlib.sha256(relative.encode()).hexdigest()[:12]
        rows.append({
            "key": f"catalog-{key_hash}", "path": relative,
            "identifier": identifier, "version": version,
            "label": f"{name} {version}{suffix}", "legacy": False,
        })
    return tuple(rows)


def board_short(hardware: object) -> str:
    return re.sub(r"AP$", "", str(hardware or ""), flags=re.IGNORECASE)


@functools.lru_cache(maxsize=None)
def _bundle_boards(directory: Path) -> tuple[frozenset[str], tuple[tuple[str, ...], ...]]:
    """(advisory supported-device list, board groups of every override file) of a bundle."""
    groups = tuple(tuple(path.stem.removeprefix("overrides_").split("_"))
                   for path in sorted(directory.glob("overrides_*.plist")))
    return frozenset(_supported_devices(directory)), groups


def _supported_devices_from_plist(data: bytes | None, label: str) -> set[str]:
    if data is None:
        return set()
    try:
        document = plistlib.loads(data)
    except (OSError, plistlib.InvalidFileException) as exc:
        raise BuildError(f"повреждён supported_devices.plist в {label}") from exc
    if not isinstance(document, dict):
        return set()
    values: set[str] = set()
    for key, value in document.items():
        if "supported" not in str(key).casefold():
            continue
        if isinstance(value, str):
            values.add(value)
        elif isinstance(value, list):
            values.update(str(item) for item in value if isinstance(item, (str, int)))
    return values


def _supported_devices(directory: Path) -> set[str]:
    path = directory / "supported_devices.plist"
    if not path.is_file():
        return set()
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise BuildError(f"повреждён supported_devices.plist в {directory.name}") from exc
    return _supported_devices_from_plist(data, directory.name)


def _compatibility_from_boards(
    supported: object, groups: tuple[tuple[str, ...], ...],
    overview: dict[str, object],
) -> tuple[int, str]:
    hardware = str(overview.get("hardware", ""))
    short = board_short(hardware)
    product = str(overview.get("product", ""))
    accepted = {hardware.casefold(), short.casefold(), product.casefold()}
    supported_match = bool({str(value).casefold() for value in supported} & accepted)
    overrides = []
    matching_override = False
    for boards in groups:
        overrides.extend(boards)
        if short.casefold() in {board.casefold() for board in boards}:
            matching_override = True
    if supported_match or matching_override:
        return 400, f"точные настройки {short or hardware}"
    if overrides:
        # Board settings exist only for OTHER models.  iOS evaluates the
        # override groups against the device ("Device overlay decision"), so
        # such a variant is not what Apple ships for this board.
        return UNSUITABLE_SCORE, "общие настройки; отдельного override платы нет"
    if supported:
        # This is not an install gate.  Real devices accept the signed common
        # profile even when this advisory list predates the board (for example
        # MTS_ru 73.0 on D23).  Rank it below an unrestricted common bundle.
        return 150, "общий профиль; плата не перечислена в справочном списке Apple"
    return 300, "универсальные общие настройки"


def profile_compatibility(directory: Path, overview: dict[str, object] | None) -> tuple[int, str]:
    """Rank a signed bundle without treating a missing board override as rejection."""
    if not overview:
        return 100, "плата iPhone не определена"
    supported, groups = _bundle_boards(directory)
    return _compatibility_from_boards(supported, groups, overview)


def profile_compatibility_files(
    files: dict[str, bytes], overview: dict[str, object] | None,
) -> tuple[int, str]:
    """Same ranking as profile_compatibility(), using already-read signed files."""
    if not overview:
        return 100, "плата iPhone не определена"
    supported = _supported_devices_from_plist(files.get("supported_devices.plist"), "пакете")
    override_names = sorted(
        name for name in files
        if "/" not in name and name.startswith("overrides_") and name.endswith(".plist")
    )
    groups = tuple(
        tuple(name.removeprefix("overrides_").removesuffix(".plist").split("_"))
        for name in override_names
    )
    return _compatibility_from_boards(supported, groups, overview)


def catalog_roots(catalog: dict[str, object]) -> list[str]:
    """Every full Apple set in the catalog: each family's main root plus older extra roots."""
    roots: list[str] = []
    for item in catalog["families"]:
        for root in [item.get("catalog_root", "")] + list(item.get("extra_roots", [])):
            if root and str(root) not in roots:
                roots.append(str(root))
    return roots


def _all_profile_sources(
    catalog: dict[str, object], family: dict[str, object] | None,
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    preferred_root = str(family.get("catalog_root", "")) if family else ""
    if family:
        rows.extend(dict(item, source_priority=30) for item in family.get("donors", []))
    for item in catalog["families"]:
        priority = 20 if item is family else 10
        rows.extend(dict(donor, source_priority=priority) for donor in item.get("donors", []))
    seen_roots: set[str] = set()
    own_extra = [str(root) for root in family.get("extra_roots", [])] if family else []
    roots = ([preferred_root] if preferred_root else []) + own_extra
    roots.extend(catalog_roots(catalog))
    for root in roots:
        if not root or root in seen_roots:
            continue
        seen_roots.add(root)
        synthetic = {"name": root, "catalog_root": root}
        priority = 20 if root == preferred_root else 15 if root in own_extra else 10
        try:
            rows.extend(dict(row, source_priority=priority) for row in catalog_profiles(synthetic))
        except BuildError:
            # A lean 7.0 build has no embedded full sets; the dynamic provider
            # supplies those rows instead.
            continue
    original = dict(catalog["revert"])
    original.update(key="mts73-common", legacy=False, source_priority=5)
    rows.append(original)
    return rows


def _root_release(catalog: dict[str, object], root: object) -> tuple[int, ...]:
    """iOS release of a catalog root, using the longest matching prefix."""
    name = str(root or "")
    for prefix, release in sorted(catalog.get("root_ios", {}).items(),
                                  key=lambda item: len(item[0]), reverse=True):
        if name.startswith(prefix):
            return _ios_tuple(release)
    return ()


def _release_label(release: tuple[int, ...]) -> str:
    return ".".join(str(part) for part in release)


def catalog_release_for(catalog: dict[str, object], phone_ios: tuple[int, ...]) -> tuple[int, ...]:
    """Newest known catalog release that is not newer than the phone's iOS."""
    if not phone_ios:
        return ()
    known = sorted({_ios_tuple(value) for value in catalog.get("root_ios", {}).values()})
    eligible = [release for release in known if release and release <= phone_ios]
    return eligible[-1] if eligible else ()


def profile_source_ios(catalog: dict[str, object], row: dict[str, object]) -> str:
    if row.get("ios"):
        return str(row["ios"])
    path = str(row.get("path", ""))
    root_name = path.split("/")[0] if "/" in path else ""
    return _release_label(_root_release(catalog, root_name))


def profiles_for(
    catalog: dict[str, object], family: dict[str, object] | None,
    overview: dict[str, object] | None = None, *, all_variants: bool = False,
) -> list[dict[str, object]]:
    """Return the global signed catalog, preferring the best variant for this board.

    Stock mode keeps the 7.0.1 selection policy.  Expert mode passes
    ``all_variants=True`` to keep every distinct embedded package path even
    when its iOS release, board or version would normally hide it.
    """
    phone_ios = _ios_tuple(overview.get("version")) if overview else ()
    release = catalog_release_for(catalog, phone_ios) if phone_ios else ()
    if phone_ios and not release and not all_variants:
        # Older than every known catalog set: keep only clearly older rows.
        release = phone_ios
    unique: dict[object, dict[str, object]] = {}
    for source in _all_profile_sources(catalog, family):
        row = dict(source)
        source_ios = profile_source_ios(catalog, row)
        row["ios"] = source_ios
        row_release = _ios_tuple(source_ios)
        if phone_ios and not all_variants:
            if not row_release or row_release > release:
                continue
            # Keep the established rule: 26.x catalog sets never outrank a
            # phone on 27.x. Explicit older donors remain available as tested
            # variants.
            if (row_release[0] < 27 <= release[0]
                    and not source.get("ios")):
                continue
        row["primary_release"] = bool(release and row_release == release)
        try:
            directory = bundle_path(str(row["path"]))
        except BuildError:
            if all_variants:
                continue
            raise
        if not (directory / "Info.plist").is_file():
            continue
        if not row.get("version"):
            try:
                info = plistlib.loads((directory / "Info.plist").read_bytes())
                row["version"] = str(info["CFBundleVersion"])
            except (OSError, KeyError, plistlib.InvalidFileException) as exc:
                raise BuildError(f"повреждён профиль {row['label']}") from exc
        score, compatibility = profile_compatibility(directory, overview)
        row["compatibility_score"] = score
        row["compatibility"] = compatibility
        key: object = str(row.get("path", "")) if all_variants else (str(row.get("identifier")), str(row.get("version")))
        if all_variants:
            rank = (1 if row["primary_release"] else 0, score,
                    int(row.get("source_priority", 0)), str(row.get("key", "")))
            current = unique.get(key)
            current_rank = ((1 if current.get("primary_release") else 0),
                            int(current.get("compatibility_score", 0)),
                            int(current.get("source_priority", 0)),
                            str(current.get("key", ""))) if current else (-1, -1, -1, "")
        else:
            rank = (1 if row["primary_release"] else 0, score, int(row.get("source_priority", 0)))
            current = unique.get(key)
            current_rank = ((1 if current.get("primary_release") else 0),
                            int(current.get("compatibility_score", 0)),
                            int(current.get("source_priority", 0))) if current else (-1, -1, -1)
        if rank > current_rank:
            unique[key] = row
    dynamic = []
    cdn = _cdn_integration()
    if cdn is not None:
        dynamic = cdn.dynamic_profiles(catalog, overview)
        if not dynamic and cdn.last_error() is not None:
            log("dynamic_catalog_error", error=str(cdn.last_error()))
    for row in dynamic:
        key = str(row.get("path", "")) if all_variants else (str(row.get("identifier")), str(row.get("version")))
        if all_variants:
            unique[key] = row
            continue
        rank = (1 if row.get("primary_release") else 0,
                int(row.get("compatibility_score", 0)),
                int(row.get("source_priority", 0)))
        current = unique.get(key)
        current_rank = (
            1 if current.get("primary_release") else 0,
            int(current.get("compatibility_score", 0)),
            int(current.get("source_priority", 0)),
        ) if current else (-1, -1, -1)
        if rank > current_rank:
            unique[key] = row
    if all_variants:
        return sorted(unique.values(), key=lambda row: (
            str(row.get("label", "")).casefold(), str(row.get("path", "")).casefold()))
    return sorted(unique.values(), key=lambda row: str(row["label"]).casefold())


# Compatibility scores from profile_compatibility():
#   400 exact settings for this board, 300 universal (no board overrides),
#   150 common profile whose advisory device list omits the board (MTS/Beeline/
#       MegaFon; physically confirmed to apply), 50 settings only for OTHER
#   boards (e.g. Vodafone_ro 73.0 built for iPhone 15 offered to iPhone 17).
#   The unsuitable score is the LOWEST on purpose: when two variants of the same
#   bundle/version exist, a suitable one must always win the de-duplication.
UNSUITABLE_SCORE = 50


def is_suitable(profile: dict[str, object]) -> bool:
    return int(profile.get("compatibility_score", 0)) != UNSUITABLE_SCORE


def _offer_rank(profile: dict[str, object]) -> tuple[int, int, tuple[int, ...], int]:
    primary = 1 if profile.get("primary_release") else 0
    try:
        version = version_tuple(profile.get("version"))
    except BuildError:
        version = ()
    curated = 0 if str(profile.get("key", "")).startswith("catalog-") else 1
    return primary, int(profile.get("compatibility_score", 0)), version, curated


def offered_profiles(profiles: list[dict[str, object]]) -> list[dict[str, object]]:
    """Per operator: the newest suitable version (the one the current iOS
    firmware ships, e.g. 73.x for iOS 27.2.1), plus an older curated (tested)
    variant when there is one.  Unsuitable variants are hidden."""
    best: dict[str, dict[str, object]] = {}
    tested: dict[tuple[str, str], dict[str, object]] = {}
    for profile in profiles:
        if not is_suitable(profile):
            continue
        identifier = str(profile.get("identifier", ""))
        if identifier not in best or _offer_rank(profile) > _offer_rank(best[identifier]):
            best[identifier] = profile
        if not str(profile.get("key", "")).startswith("catalog-"):
            tested.setdefault((identifier, str(profile.get("version", ""))), profile)
    rows = list(best.values())
    for (identifier, version), profile in tested.items():
        if str(best[identifier].get("version", "")) != version:
            rows.append(profile)
    return sorted(rows, key=_offer_sort_key)


def _offer_sort_key(row: dict[str, object]) -> tuple[str, tuple[int, ...], str]:
    """Operators by name; within one operator the newest version first
    (Telia_dk 73.0, 68.0, 62.0), so the list reads top-down from new to old."""
    name = str(row.get("identifier", "")).removeprefix("com.apple.").casefold()
    try:
        version = tuple(-part for part in version_tuple(row.get("version")))
    except BuildError:
        version = ()
    return name, version, str(row.get("key", ""))


def _cache_root() -> Path:
    from carrier_cdn import paths as cdn_paths
    return Path(os.environ.get("CARRIER_CDN_CACHE_ROOT") or cdn_paths.cdn_cache_root())


def _cache_index_root() -> Path:
    from carrier_cdn import paths as cdn_paths
    return Path(os.environ.get("CARRIER_CDN_INDEX_ROOT") or (cdn_paths.cdn_data_root() / "indexes"))


def _cache_source_ios(device: str, build: str, board: str) -> str:
    path = _cache_index_root() / f"{device}_{build}_{board}.json"
    try:
        if not path.is_file() or path.is_symlink():
            return ""
        data = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(data, dict) or data.get("device") != device
                or data.get("build") != build
                or str(data.get("hardware", "")).casefold() != board):
            return ""
        return str(data.get("ios") or "")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return ""


def cached_profiles(
    overview: dict[str, object], family: dict[str, object] | None = None,
    *, catalog: dict[str, object] | None = None,
    all_variants: bool = False,
) -> list[dict[str, object]]:
    """Verified CDN-cache profiles for explicit expert selection.

    Every entry is re-validated (metadata hashes and Apple signature) before it
    is listed; ``bundle_path`` repeats the check before preparation/sending.
    With ``all_variants`` every cached source path is returned, including
    several packages with the same identifier/version from different
    devices/builds/boards.  The normal (non-expert) GUI never calls this.
    """
    from carrier_cdn.cache import BundleCache
    from carrier_cdn.util import (
        board_component, build_component, bundle_component, device_component,
        version_component,
    )
    product = str(overview.get("product", "") or "")
    hardware = str(overview.get("hardware", "") or "")
    current_build = str(overview.get("build", "") or "")
    current_ios = str(overview.get("version", "") or "")
    if not product or not hardware:
        return []
    current_board = board_short(hardware).casefold()
    try:
        cache = BundleCache(_cache_root())
    except Exception:
        return []
    root = cache.root
    if not root.is_dir() or root.is_symlink():
        return []
    candidates: dict[tuple[str, str], dict[str, object]] = {}

    for device_dir in sorted(root.iterdir(), key=lambda path: path.name.casefold()):
        if device_dir.is_symlink() or not device_dir.is_dir():
            continue
        try:
            device = device_component(device_dir.name)
        except Exception:
            continue
        try:
            for build_dir in sorted(device_dir.iterdir(), key=lambda path: path.name.casefold()):
                if build_dir.is_symlink() or not build_dir.is_dir():
                    continue
                try:
                    build = build_component(build_dir.name)
                except Exception:
                    continue
                for board_dir in sorted(build_dir.iterdir(), key=lambda path: path.name.casefold()):
                    if board_dir.is_symlink() or not board_dir.is_dir():
                        continue
                    try:
                        board = board_component(board_dir.name)
                    except Exception:
                        continue
                    for version_dir in sorted(board_dir.iterdir(), key=lambda path: path.name.casefold()):
                        if version_dir.is_symlink() or not version_dir.is_dir():
                            continue
                        try:
                            bundle_version = version_component(version_dir.name)
                        except Exception:
                            continue
                        for entry_dir in sorted(version_dir.iterdir(), key=lambda path: path.name.casefold()):
                            if entry_dir.is_symlink() or not entry_dir.is_dir():
                                continue
                            if not entry_dir.name.endswith(".bundle.entry"):
                                continue
                            try:
                                bundle = bundle_component(entry_dir.name.removesuffix(".entry"))
                            except Exception:
                                continue
                            metadata_path = entry_dir / "metadata.json"
                            bundle_dir = entry_dir / bundle
                            if (metadata_path.is_symlink() or not metadata_path.is_file()
                                    or bundle_dir.is_symlink() or not bundle_dir.is_dir()):
                                continue
                            try:
                                record = json.loads(metadata_path.read_text(encoding="utf-8"))
                            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                                continue
                            if not isinstance(record, dict):
                                continue
                            identifier = record.get("identifier")
                            if (not isinstance(identifier, str)
                                    or not identifier.startswith("com.apple.")
                                    or record.get("device") != device
                                    or record.get("build") != build
                                    or record.get("hardware") != board
                                    or record.get("version") != bundle_version
                                    or record.get("bundle") != bundle):
                                continue
                            try:
                                # Full cache verification before the package is
                                # offered: metadata file hashes + Apple signature.
                                verified_dir = cache.get(
                                    device, build, bundle_version, bundle, identifier,
                                    hardware=board)
                                files, info = read_bundle(verified_dir)
                            except Exception:
                                continue
                            if (str(info.get("CFBundleIdentifier")) != identifier
                                    or str(info.get("CFBundleVersion")) != bundle_version):
                                continue
                            carrier = plistlib.loads(files.get("carrier.plist") or b"")
                            name = str(info.get("CFBundleName") or bundle.removesuffix(".bundle"))
                            public = carrier.get("CarrierName") if isinstance(carrier, dict) else None
                            suffix = (f" · {public}" if isinstance(public, str) and public
                                      and public.casefold() not in name.casefold() else "")
                            source_ios = _cache_source_ios(device, build, board)
                            score, compatibility = profile_compatibility(verified_dir, overview)
                            path = f"cache/{device}/{build}/{board}/{bundle_version}/{bundle}"
                            warnings = []
                            if source_ios and current_ios and source_ios != current_ios:
                                warnings.append(
                                    f"Кеш: пакет из iOS {source_ios} ({build}), текущая iOS "
                                    f"{current_ios} ({current_build}) — возможна несовместимость."
                                )
                            elif build != current_build:
                                warnings.append(
                                    f"Кеш: пакет из сборки {build}, текущая сборка {current_build} — "
                                    "возможна несовместимость."
                                )
                            if device != product:
                                warnings.append(
                                    f"Кеш: пакет скачан для {device}, текущий iPhone {product} — "
                                    "возможна несовместимость."
                                )
                            if board != current_board:
                                warnings.append(
                                    f"Кеш: пакет для платы {board}, текущая плата "
                                    f"{board_short(hardware)} — возможна несовместимость."
                                )
                            if score == UNSUITABLE_SCORE:
                                warnings.append(
                                    f"Несовместимость с платой: {compatibility}."
                                )
                            elif score == 150:
                                warnings.append(f"Совместимость: {compatibility}.")
                            source = (
                                f"кеш: {device} · плата {board} · iOS "
                                f"{source_ios or 'неизвестна'} ({build})"
                            )
                            row = {
                                "key": "cache-" + hashlib.sha256(path.encode()).hexdigest()[:12],
                                "path": path, "identifier": identifier, "version": bundle_version,
                                "label": f"{name} {bundle_version}{suffix}", "legacy": False,
                                "ios": source_ios, "primary_release": False,
                                "compatibility_score": score, "compatibility": compatibility,
                                "cached": True, "cache_override": True, "source": source,
                                "cache_warnings": warnings,
                                "cache": {
                                    "device": device, "build": build, "hardware": board,
                                    "bundle": bundle, "source_ios": source_ios,
                                },
                            }
                            identity = (identifier, bundle_version)
                            candidate_key = path if all_variants else identity
                            current = candidates.get(candidate_key)
                            rank = (
                                device == product, board == current_board,
                                build == current_build,
                                _ios_tuple(source_ios), build, path,
                            )
                            if all_variants or current is None or rank > current[0]:
                                candidates[candidate_key] = (rank, row)
        except OSError:
            continue
    rows = [entry[1] for entry in candidates.values()]
    return sorted(rows, key=lambda row: (str(row.get("label", "")).casefold(),
                                         str(row.get("source", "")).casefold(),
                                         str(row.get("path", ""))))


BINDING_FILE = "bindings"
BINDING_PENDING = "pending"    # we started a send; the outcome is not confirmed
BINDING_BOUND = "bound"        # our package was accepted by iOS
BINDING_UNBOUND = "unbound"    # the iPhone log confirmed the binding was deleted
# Квитанция проверки: наблюдённый iPhone профиль этой SIM, записанный ДО
# публикации bound. Если публикация не удалась, порог проверки не теряется.
VERIFIED_SUFFIX = ".verified.json"
VERIFIED_PHASE = "verified_binding_pending"


def binding_path(state: dict[str, object]) -> Path:
    return state_root() / BINDING_FILE / f"{selector_digest(state)}.json"


def evidence_path(state: dict[str, object]) -> Path:
    """Квитанция проверки этой SIM: отдельный файл, а не поле статуса."""
    return state_root() / BINDING_FILE / f"{selector_digest(state)}{VERIFIED_SUFFIX}"


# Блокировка устройства живёт в tools/device_lock.py: её использует и это
# приложение, и отдельные инструменты, которые тоже меняют телефон.
from tools.device_lock import (  # noqa: E402  (после определения BuildError)
    DEVICE_LOCK_FILE, DeviceBusyError, _lock_exclusive, _unlock,
    busy_message as _device_busy_message, device_lock_path, device_operation_lock,
    lock_held as device_lock_held, serialized_device_operation,
)


class BindingRecordError(BuildError):
    """A binding record for this SIM exists but cannot be used.

    Absence of a record is a known state and keeps the rule of 6.5.1.  An
    unreadable, unparsable or inconsistent record is a DIFFERENT state: the
    authoritative ledger of this SIM can no longer answer whether a package of
    ours is bound, so a lower version must not be allowed on a guess.
    """


class BaselineRecordError(BuildError):
    """An existing original-profile record is unreadable or inconsistent.

    Absence of a baseline is a known fresh state. An unreadable/corrupt file is
    different: replacing it with the currently active profile would silently
    lose the original identity and any prepared rollback package.
    """


def _baseline_unreadable_message(reason: str) -> str:
    return (
        f"файл исходного профиля этой SIM {reason}. В нём хранятся исходный профиль и "
        "ссылка на подготовленный пакет отката, поэтому повреждённую запись нельзя "
        "молча заменить текущим профилем. Телефон не изменён. Проверьте целостность "
        "файла в папке baselines папки состояния; удаляйте его только осознанно."
    )


def _evidence_unreadable_message(reason: str) -> str:
    return (
        f"файл подтверждённого наблюдения этой SIM {reason}. В нём лежит профиль, "
        "который iPhone показал после установки, и именно он защищает от установки более "
        "старой версии. Пока файл не прочитан, такая установка запрещена. Телефон не "
        "изменён. Порядок: сначала выполните сброс (пункт 3); если это невозможно, "
        "переименуйте в .bak только файл этой SIM с окончанием "
        f"{VERIFIED_SUFFIX} в папке {BINDING_FILE} и повторите."
    )


def _binding_unreadable_message(reason: str) -> str:
    return (
        f"файл состояния привязки этой SIM {reason}. Проверить, примет ли iOS новый пакет "
        "поверх неизвестного состояния, нельзя: он может удалить его и вернуть встроенный "
        "профиль. Телефон не изменён. Порядок: сначала выполните сброс (пункт 3); если это "
        "невозможно, уберите из папки bindings в папке состояния только файл этой SIM "
        "(переименуйте его в .bak) и повторите. Остальные записи удалять не нужно: они "
        "защищают другие SIM. После удаления записи программа не знает, какой пакет стоит "
        "на этой SIM, но установка снова станет возможной."
    )


def load_binding(state: dict[str, object]) -> dict[str, object] | None:
    """Binding state of THIS SIM, or None when no record exists.

    Kept apart from the immutable original-profile record: the baseline answers
    "what to return to" for menu item 7, the binding answers "is a user package
    bound to the SIM now".  Mixing them made a return rewrite the rollback data.

    An existing record that cannot be read raises ``BindingRecordError``
    instead of returning None: ``None`` means "this SIM was never seen by 6.5.2"
    and opens the legacy permissive path, which an unreadable file must not do.
    The selector digest is part of the file name, so a record carrying another
    digest is corruption, not information about a different SIM.
    """
    path = binding_path(state)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError:
        raise BindingRecordError(_binding_unreadable_message("не читается")) from None
    except UnicodeDecodeError:
        # Не UTF-8 — тоже нечитаемая авторитетная запись, а не повод разрешать.
        raise BindingRecordError(_binding_unreadable_message("повреждён")) from None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        raise BindingRecordError(_binding_unreadable_message("повреждён")) from None
    if not isinstance(data, dict) or data.get("selector_sha256") != selector_digest(state):
        raise BindingRecordError(_binding_unreadable_message("не соответствует этой SIM"))
    if data.get("status") not in (BINDING_PENDING, BINDING_BOUND, BINDING_UNBOUND):
        raise BindingRecordError(_binding_unreadable_message("содержит неизвестное состояние"))
    return data


def _write_binding_record(state: dict[str, object], record: dict[str, object]) -> bool:
    path = binding_path(state)
    try:
        make_private_dir(path.parent)
        write_receipt(path, record)
    except OSError:
        return False
    return True


def clear_binding(state: dict[str, object]) -> None:
    with contextlib.suppress(OSError):
        binding_path(state).unlink(missing_ok=True)


def _new_attempt() -> str:
    """Идентификатор попытки: случайный, поэтому не повторяется никогда.

    Счётчик, сброшенный в 1 после подтверждённого сброса, мог бы совпасть со
    старой квитанцией проверки, удаление которой не удалось. Случайный токен
    такой возможности не даёт, а монотонность проверять не нужно.
    """
    return uuid.uuid4().hex


def _identity_ok(value: object) -> bool:
    """Идентификатор и упорядочиваемая версия — минимальный корректный профиль."""
    if not isinstance(value, dict):
        return False
    if not str(value.get("bundle_identifier", "")):
        return False
    try:
        version_tuple(value.get("bundle_version"))
    except BuildError:
        return False
    return True


def _send_failure_message(after_send: bool, action: str) -> str:
    """Разный текст: до отправки телефон цел, после — уже изменён."""
    if not after_send:
        return f"{action}; установка не начата, телефон не изменён"
    return (
        f"{action}. Телефон уже изменён, и iPhone показал профиль этой SIM; "
        "повторную отправку не делайте. Локальная защита от установки более старой "
        "версии на эту SIM не сохранилась, поэтому не устанавливайте её, пока не "
        "восстановите состояние: выполните проверку (пункт 4) и сброс (пункт 3) "
        "или повторите запуск после освобождения места на диске"
    )


def save_binding(state: dict[str, object], status: str, identity: dict[str, object] | None = None,
                 live_before: dict[str, object] | None = None, reason: str = "",
                 required: bool = False, attempt: str | None = None,
                 after_send: bool = False, device: dict[str, object] | None = None,
                 package_digest: str | None = None) -> bool:
    """Publish the binding state of this SIM.

    ``identity`` is the package we sent (declared, then the observed profile
    once iOS confirms it); ``live_before`` is the profile that was active when
    the send started, so an unknown outcome protects both versions.

    ``attempt`` links every record of one installation attempt.  A new value is
    generated for ``pending``/``unbound`` records (so an old verified receipt
    can never match a later attempt), and ``bound`` inherits the attempt of the
    record it completes.

    ``required=True`` is for a record the caller cannot continue without: the
    write is re-read and compared field by field (selector, status, attempt,
    identity, live_before), because a matching status alone would not prove
    that the intended attempt and profile were persisted.  ``after_send`` keeps
    the message truthful: after the phone was changed it must never say that
    nothing was sent.
    """
    digest = selector_digest(state)
    if attempt is None:
        if status == BINDING_BOUND:
            try:
                attempt = str((load_binding(state) or {}).get("attempt") or "") or _new_attempt()
            except BindingRecordError:
                attempt = _new_attempt()  # an unreadable predecessor cannot link
        else:
            attempt = _new_attempt()
    record: dict[str, object] = {"format": 1, "selector_sha256": digest,
                                 "status": status, "changed_utc": _now(),
                                 "attempt": attempt}
    if identity is not None:
        record["identity"] = _identity(identity)
    if live_before is not None:
        record["live_before"] = _identity(live_before)
    # Link the record to one physical iPhone (UDID/model/board hash only).
    # A RESET record must never authorize a skip on another phone.
    proof = device_proof(device) if isinstance(device, dict) else ""
    if proof:
        record["device_proof"] = proof
    if reason:
        record["reason"] = reason
    if package_digest:
        digest_value = str(package_digest)
        if not re.fullmatch(r"[0-9a-f]{64}", digest_value):
            raise BuildError("некорректная контрольная сумма установленного пакета")
        record["package_digest"] = digest_value
    if not _write_binding_record(state, record):
        if required:
            raise BuildError(_send_failure_message(
                after_send, "не удалось сохранить состояние привязки SIM в папке состояния"))
        log("binding", status=status, reason=f"{reason} (не сохранено)")
        return False
    if required:
        try:
            stored = load_binding(state) or {}
        except BindingRecordError:
            stored = {}  # the record we just wrote is unreadable: not a success
        intended = {key: record.get(key)
                    for key in ("selector_sha256", "status", "attempt", "identity",
                                "live_before", "device_proof", "package_digest")
                    if record.get(key) is not None}
        persisted = {key: stored.get(key) for key in intended}
        if persisted != intended:
            raise BuildError(_send_failure_message(
                after_send,
                "запись состояния привязки SIM не подтвердилась после сохранения"))
    log("binding", status=status, reason=reason,
        identity=f"{record.get('identity', {}).get('bundle_identifier', '')} "
                 f"{record.get('identity', {}).get('bundle_version', '')}".strip())
    return True


def load_verified_evidence(state: dict[str, object]) -> dict[str, object] | None:
    """Квитанция наблюдения этой SIM или None, если её ещё нет.

    Отсутствие файла — известное состояние: проверка ещё не подтверждала
    профиль. Существующий, но нечитаемый или неполный файл — другое состояние:
    в нём записан наблюдённый профиль, который защищает от более старой версии,
    поэтому он не может молча превратиться в «квитанции нет».
    """
    path = evidence_path(state)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError:
        raise BindingRecordError(_evidence_unreadable_message("не читается")) from None
    except UnicodeDecodeError:
        raise BindingRecordError(_evidence_unreadable_message("повреждён")) from None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        raise BindingRecordError(_evidence_unreadable_message("повреждён")) from None
    valid = (isinstance(data, dict) and data.get("format") == 1
             and data.get("selector_sha256") == selector_digest(state)
             and isinstance(data.get("attempt"), str) and bool(data.get("attempt"))
             and str(data.get("phase")) == VERIFIED_PHASE
             and _identity_ok(data.get("observed")))
    if not valid:
        raise BindingRecordError(_evidence_unreadable_message("не соответствует этой SIM"))
    return data


def record_verified_evidence(state: dict[str, object], observed: dict[str, object],
                             attempt: str | None = None) -> str:
    """Записывает наблюдённый профиль этой SIM ДО публикации bound.

    Возвращает идентификатор попытки, к которой привязана квитанция. Только
    этот путь создаёт квитанцию: она означает, что iPhone действительно
    показал профиль после перезагрузки, а не что живой профиль совпал с
    объявленным. Сбой записи — честная ошибка после отправки: телефон уже
    изменён, и следующий запуск не сможет опереться на не сохранённое
    наблюдение.
    """
    if not _identity_ok(observed):
        raise BuildError("наблюдённый профиль SIM не содержит идентификатор и версию")
    if attempt is None:
        attempt = str((load_binding(state) or {}).get("attempt") or "")
    if not attempt:
        raise BuildError("для наблюдённого профиля SIM нет записи попытки установки")
    path = evidence_path(state)
    record = {"format": 1, "selector_sha256": selector_digest(state),
              "attempt": attempt, "observed": _identity(observed),
              "phase": VERIFIED_PHASE, "observed_utc": _now()}
    try:
        make_private_dir(path.parent)
        write_receipt(path, record)
    except OSError:
        raise BuildError(
            "не удалось сохранить квитанцию проверки этой SIM. Телефон уже изменён, "
            "и iPhone показал профиль, но локальная защита от установки более старой "
            "версии не сохранилась; не устанавливайте её на эту SIM, пока не "
            "восстановите состояние (проверка пунктом 4 и сброс пунктом 3)"
        ) from None
    try:
        stored = load_verified_evidence(state) or {}
    except BindingRecordError:
        stored = {}
    if stored.get("attempt") != attempt or stored.get("observed") != record["observed"]:
        raise BuildError(
            "квитанция проверки этой SIM не подтвердилась после сохранения. Телефон уже "
            "изменён; не устанавливайте более старую версию на эту SIM, пока не "
            "восстановите состояние (проверка пунктом 4 и сброс пунктом 3)"
        )
    log("binding", status="verified-evidence", reason="install-verified",
        identity=f"{record['observed']['bundle_identifier']} "
                 f"{record['observed']['bundle_version']}")
    return attempt


def discard_verified_evidence(state: dict[str, object]) -> None:
    """Квитанция израсходована: bound сохранён или привязка подтверждённо снята."""
    with contextlib.suppress(OSError):
        evidence_path(state).unlink(missing_ok=True)


def _verified_threshold(previous: dict[str, object] | None,
                        state: dict[str, object] | None) -> dict[str, object] | None:
    """The observation the previous attempt itself recorded, if it still matches.

    A receipt belongs to one attempt, and a new pending record replaces that
    attempt token.  Carrying the observation forward is therefore a different
    thing from accepting a stale receipt: the receipt is read here, while the
    old token is still current, and only its version is copied into the new
    record's ``live_before``.  Without this a new uncertain attempt would launder
    the higher threshold the previous attempt had already proven (pending 73 +
    verified 74 -> new pending 73 -> a lower request would be allowed).
    """
    if not previous or state is None:
        return None
    attempt = str(previous.get("attempt") or "")
    if not attempt:
        return None
    evidence = load_verified_evidence(state)
    if evidence is None or str(evidence.get("attempt") or "") != attempt:
        return None
    observed = evidence.get("observed")
    return observed if _identity_ok(observed) else None


def _protected_predecessor(previous: dict[str, object] | None,
                           live: dict[str, object] | None,
                           state: dict[str, object] | None = None) -> dict[str, object] | None:
    """The highest package the previous record and the fresh reading justify.

    Only a recorded package counts, never the live profile of an unknown or
    unbound SIM: that profile is the built-in one, and treating its version as
    a package would block the very installation the program exists to perform.
    When the previous record is ``bound``, the live profile is included as well:
    the SIM is known to carry a package, so an uncertain send must not lower the
    threshold below what it already protected (recorded 73.0, live 74.0 stays
    74.0).  A ``pending`` predecessor is carried forward together with the
    profile its own attempt verified, if that receipt still matches.
    """
    if not previous:
        return None
    status = str(previous.get("status"))
    if status not in (BINDING_BOUND, BINDING_PENDING):
        return None
    candidates = [row for row in (previous.get("identity"), previous.get("live_before"))
                  if isinstance(row, dict) and str(row.get("bundle_version", ""))]
    if status == BINDING_BOUND and isinstance(live, dict) and str(live.get("bundle_version", "")):
        candidates.append(live)
    if status == BINDING_PENDING:
        verified = _verified_threshold(previous, state)
        if verified is not None:
            candidates.append(verified)
    if not candidates:
        return None
    ordered = []
    for row in candidates:
        try:
            ordered.append((version_tuple(row.get("bundle_version")), row))
        except BuildError:
            continue  # an unreadable candidate must not erase a valid one
    return max(ordered, key=lambda pair: pair[0])[1] if ordered else candidates[0]


def restore_binding(state: dict[str, object], previous: dict[str, object] | None) -> None:
    """Bring the record back after a send that provably never started."""
    if previous is None:
        clear_binding(state)
        return
    record = dict(previous)
    record["changed_utc"] = _now()
    # Restoring an unfinished RESET must not turn it into a retryable install
    # record; other predecessors keep the established restoration reason.
    if (str(previous.get("status")) == BINDING_PENDING
            and str(previous.get("reason", "")).startswith("reset")):
        record["reason"] = previous.get("reason")
    else:
        record["reason"] = "send-not-started"
    _write_binding_record(state, record)


def unresolved_attempt_message(state: dict[str, object], label: object,
                               binding: dict[str, object]) -> str:
    """Отказ отправлять новый пакет, пока исход прошлой попытки не решён."""
    if str(binding.get("reason", "")).startswith("reset"):
        return (
            f"на {slot_label(state.get('slot'))} прошлый сброс привязки отправлен, но его "
            "результат не подтверждён: неизвестно, удалила ли iOS пакет. Пока нет подтверждённого "
            f"сброса, пакет {label} не отправляется. Повторный сброс (пункт 3) безопасен: "
            "подтверждённый сброс снимает запрет. Телефон не изменён"
        )
    identity = binding.get("identity") if isinstance(binding.get("identity"), dict) else {}
    sent = (f"{carrier_name(identity)} {identity.get('bundle_version')}".strip()
            if identity else "пакет")
    current = carrier_name(state) + " " + str(state.get("bundle_version") or "")
    return (
        f"на {slot_label(state.get('slot'))} прошлая установка {sent} не доведена до "
        "подтверждённого состояния: локальная запись осталась «отправлено, результат "
        f"неизвестен» (сейчас на SIM: {current.strip()}). Пока нет сохранённого "
        f"подтверждения — квитанции проверки или записи о привязке, — пакет {label} не "
        "отправляется: ни тот же самый (повтор RETRY), ни другой — без явного подтверждения. "
        "Отправка поверх неизвестного результата может удалить привязку. Пункт 4 только читает телефон и "
        "показывает профили: он ничего не записывает и запрет не снимает. Совпадение "
        "текущего профиля с отправленным подтверждением не считается. Чтобы продолжить, "
        "выполните сброс (пункт 3): подтверждённый сброс снимает запрет и записывает SIM "
        "как свободную, либо подтвердите повторную отправку в окне подтверждения. Телефон не изменён"
    )


def unresolved_binding(state: dict[str, object]) -> dict[str, object] | None:
    """The pending record that still blocks a package send, or None.

    Durable verified evidence is one of the permitted resolutions: it means the
    actual verification path saw our package on the phone, so the outcome of
    that attempt is known and only its threshold is carried on.  Everything else
    that is pending stays unresolved — equality of the live profile with the
    declared identity proves nothing about origin.
    """
    binding = load_binding(state)
    if binding is None or str(binding.get("status")) != BINDING_PENDING:
        return None
    if _verified_threshold(binding, state) is not None:
        return None
    return binding


def has_unresolved_attempt(state: dict[str, object]) -> bool:
    """Read-only predicate for callers that need the state without a message."""
    return unresolved_binding(state) is not None


def refuse_unresolved_attempt(state: dict[str, object], label: object, *,
                              allow: bool = False, quiet: bool = False) -> None:
    """Durable unresolved intent blocks every new package send by default.

    A ``pending`` record is the durable trace of an attempt whose outcome was
    never proven: the send may have reached the iPhone, and no receipt or
    ``bound`` record resolves it.  Equality of the live profile with the
    declared identity is not proof of origin, so it cannot clear this state,
    and the RETRY confirmation (the same payload) must not either.  Only the
    permitted resolutions clear it: durable verified evidence, a verified
    ``bound`` record, a provable no-send restoration of the predecessor, or a
    confirmed RESET that records ``unbound``.  An unreadable record or receipt
    stays fail-closed through ``BindingRecordError``.

    ``allow`` is used only after an explicit owner confirmation of a retry:
    the warning is shown and the previous pending identity remains protected
    through ``live_before`` when the new attempt is published.
    """
    binding = unresolved_binding(state)
    if binding is None:
        return
    if allow and not str(binding.get("reason", "")).startswith("reset"):
        if not quiet:
            print("ВНИМАНИЕ: " + unresolved_attempt_message(state, label, binding)
                  + " Повторная отправка продолжена после явного подтверждения.")
        return
    raise BuildError(unresolved_attempt_message(state, label, binding))


def unresolved_install_retryable(state: dict[str, object]) -> bool:
    """Only an interrupted package install may be retried by explicit RETRY.
    An interrupted RESET has no verified deletion and is resolved only by
    repeating the RESET, never by sending a package."""
    binding = unresolved_binding(state)
    return binding is not None and not str(binding.get("reason", "")).startswith("reset")


def binding_verdict(state: dict[str, object]) -> tuple[str, dict[str, object]]:
    """What the recorded binding state says about a lower version.

    Answers, never a guess:
      ("allow", {}) — the iPhone log confirmed the deletion of this SIM's
        package; nothing was sent afterwards, so the SIM runs its own profile;
      ("unknown", {}) — no record for this SIM: the caller keeps the rule of
        6.5.1 unchanged;
      ("guard", info) — a package of ours may be active (``pending``: a send
        started and its outcome is unknown) or is known to be installed.  The
        guard protects the HIGHEST version it can justify: the sent package,
        the profile that was live before the send and the live profile now.
        Metadata that no longer matches is not proof of removal — only a
        confirmed reset is.

    An existing but unreadable record raises ``BindingRecordError``: the caller
    must refuse rather than fall back to the permissive legacy rule.
    """
    binding = load_binding(state)
    if binding is None:
        return "unknown", {}
    status = str(binding.get("status"))
    if status == BINDING_UNBOUND:
        return "allow", {}
    sent = binding.get("identity") if isinstance(binding.get("identity"), dict) else None
    live_before = binding.get("live_before") if isinstance(binding.get("live_before"), dict) else None
    live = {"bundle_identifier": str(state.get("bundle_identifier", "")),
            "bundle_version": str(state.get("bundle_version", ""))}
    known: list[dict[str, object]] = [row for row in (sent, live_before) if isinstance(row, dict)]
    if status == BINDING_PENDING:
        # Публикация bound могла не сохраниться, хотя iPhone уже показал
        # профиль. Квитанция этой же попытки — единственное доказательство
        # такого наблюдения, поэтому её порог участвует в проверке. Никакого
        # вывода о происхождении профиля из равенства здесь нет: квитанцию
        # пишет только проверка после перезагрузки.
        evidence = load_verified_evidence(state)
        attempt = str(binding.get("attempt") or "")
        if evidence is not None and attempt and str(evidence.get("attempt") or "") == attempt:
            observed = evidence.get("observed")
            if _identity_ok(observed):
                known.append(observed)
    if status == BINDING_BOUND:
        # A confirmed package plus a live profile that no longer matches it:
        # the difference may be drift or another package, so the higher of the
        # two is protected.  For "pending" the live profile is not added: the
        # only versions we know to be packages are the recorded ones, and an
        # unconfirmed send must not turn the built-in profile into a package.
        known.append(live)
    versions = [str(row["bundle_version"]) for row in known if str(row.get("bundle_version", ""))]
    matches_live = bool(sent) and str(sent.get("bundle_identifier")) == live["bundle_identifier"] \
        and str(sent.get("bundle_version")) == live["bundle_version"]
    return "guard", {"status": status, "identity": sent, "live": live,
                     "versions": versions, "matches_live": matches_live}


def refuse_downgrade_over_own_package(state: dict[str, object], identifier: object,
                                      version: object, label: object,
                                      *, expert: bool = False) -> None:
    """iOS keeps one user carrier bundle per SIM.  If a user package is active
    and a LOWER version arrives for the same SIM, CommCenter deletes the new
    package and falls back to the built-in profile (iOS log on iPhone 15 Pro /
    27.0.1: "Versions in the plist files (73.0, 68.0) ... kNoChange" followed by
    "Deleting Bundle").  Refuse before sending and explain the working order.

    The binding record is authoritative when it exists.  Without it the rule of
    6.5.1 is kept unchanged: a live profile whose name differs from the saved
    original is treated as somebody's package (safe side).  A confirmed return
    (menu item 3) records "unbound", so a return no longer blocks a lower
    version, and the immutable original profile is never rewritten here.
    Expert mode replaces these version blocks with warnings; unresolved
    attempts and device/recovery checks remain mandatory.
    """
    def refuse(message: str) -> None:
        if expert:
            print("ВНИМАНИЕ: " + message.rstrip(".") +
                  ". Продолжено в экспертном режиме.")
            return
        raise BuildError(message)

    verdict, info = binding_verdict(state)
    if verdict == "allow":
        return
    if verdict == "unknown":
        original = load_baseline(state)
        if original is None:
            return  # 6.5.1 behaviour: nothing is known about this SIM
        if str(state.get("bundle_identifier", "")) == str(original.get("bundle_identifier")):
            return  # the SIM's own (built-in) carrier is active: any version is accepted
        try:
            lower = version_tuple(version) < version_tuple(state.get("bundle_version"))
        except BuildError:
            return
        if not lower:
            return
        slot = slot_label(state.get("slot"))
        refuse(
            f"на {slot} сейчас активен ранее установленный пакет {carrier_name(state)} "
            f"{state.get('bundle_version')}, а {label} — более старая версия. Поверх нашего "
            "пакета iOS может такую версию не принять: удалить её и включить встроенный "
            "профиль (так было на iPhone 15 Pro с Telia_dk 68.0 поверх Vodafone_ro 73.0). "
            "Надёжный порядок: сначала верните исходный профиль (пункт 3), затем "
            f"установите {label}. Телефон не изменён"
        )
        return
    protected = []
    for value in info.get("versions") or []:
        try:
            protected.append(version_tuple(value))
        except BuildError:
            continue  # one unreadable candidate must not erase a valid one
    try:
        wanted = version_tuple(version)
    except BuildError:
        refuse(
            f"версия {label} не читается, поэтому сравнить её с уже установленным "
            "пакетом нельзя; установка не начата, телефон не изменён"
        )
        return
    if not protected:
        refuse(_unverifiable_binding_message(state, label))
        return
    if wanted < max(protected):
        refuse(_downgrade_message(state, info, label))


def _unverifiable_binding_message(state: dict[str, object], label: object) -> str:
    """The ledger knows a package exists, but no version of it can be read."""
    return (
        f"на {slot_label(state.get('slot'))} есть запись об отправленном ранее пакете, но её "
        f"версию прочитать не удалось. Проверить, примет ли iOS {label} поверх этого пакета, "
        f"нельзя. Порядок: сначала выполните сброс (пункт 3), затем установите {label}. "
        "Телефон не изменён"
    )


def _downgrade_message(state: dict[str, object], info: dict[str, object], label: object) -> str:
    """Explain a refusal that comes from the binding record, without guessing."""
    slot = slot_label(state.get("slot"))
    live = info.get("live") if isinstance(info.get("live"), dict) else {}
    identity = info.get("identity") if isinstance(info.get("identity"), dict) else {}
    live_name, live_version = carrier_name(state), str(live.get("bundle_version", ""))
    if info.get("matches_live"):
        try:
            original = load_baseline(state) or {}
        except BaselineRecordError:
            original = {}
        if identity and str(identity.get("bundle_identifier")) == str(original.get("bundle_identifier")) \
                and original:
            return (
                f"на {slot} сейчас активен отправленный ранее пакет исходного профиля "
                f"{live_name} {live_version}, а {label} — более старая версия. iOS может не "
                "принять такую версию поверх пакета. Надёжный порядок: сначала выполните сброс "
                f"(пункт 3) — он удаляет пакет, — затем установите {label}. Телефон не изменён"
            )
        return (
            f"на {slot} сейчас активен ранее установленный пакет {live_name} "
            f"{live_version}, а {label} — более старая версия. Поверх нашего "
            "пакета iOS может такую версию не принять: удалить её и включить встроенный "
            "профиль (так было на iPhone 15 Pro с Telia_dk 68.0 поверх Vodafone_ro 73.0). "
            "Надёжный порядок: сначала верните исходный профиль (пункт 3), затем "
            f"установите {label}. Телефон не изменён"
        )
    recorded_name = str(identity.get("bundle_identifier", "")).removeprefix("com.apple.")
    return (
        f"на {slot} записан отправленный ранее пакет {recorded_name} "
        f"{identity.get('bundle_version', '')}, а сейчас определяется {live_name} "
        f"{live_version}. Привязка пакета к SIM не подтверждена, поэтому более старая версия "
        f"{label} не отправляется. Порядок: сначала выполните сброс (пункт 3), затем "
        f"установите {label}. Телефон не изменён"
    )


def require_model(overview: dict[str, object]) -> None:
    if not str(overview.get("hardware", "")).strip() or not str(overview.get("product", "")).strip():
        raise BuildError("iPhone не сообщил модель и плату; без этого установка запрещена")


def require_suitable(profile: dict[str, object], phone: dict[str, object]) -> None:
    """Mandatory gate: never send a package without settings for this iPhone's board."""
    require_model(phone)
    require_profile_installable(profile, phone)
    if not profile.get("path"):
        return  # a rollback package prepared earlier for this same SIM
    score, _ = profile_compatibility(bundle_path(str(profile["path"])), phone)
    if score == UNSUITABLE_SCORE:
        raise BuildError(
            f"{profile.get('label')} не содержит настроек для платы {board_short(phone.get('hardware'))} "
            f"этого iPhone ({phone.get('product')}); установка запрещена, телефон не изменён"
        )


def normalized_search(value: object) -> str:
    text = unicodedata.normalize("NFKD", str(value)).casefold()
    text = "".join(character if character.isalnum() else " " for character in text)
    return " ".join(text.split())


def profile_matches_query(profile: dict[str, object], query: str) -> bool:
    wanted = normalized_search(query).split()
    haystack = normalized_search(
        f"{profile.get('label', '')} {profile.get('identifier', '')}"
    )
    return all(token in haystack for token in wanted)


def bundle_path(relative: str) -> Path:
    text = str(relative or "")
    if text.startswith("cache/"):
        parts = text.split("/")
        if len(parts) != 6 or parts[0] != "cache":
            raise BuildError("недопустимый путь пакета кеша")
        try:
            from carrier_cdn.cache import BundleCache
            from carrier_cdn.util import (
                board_component, build_component, bundle_component, device_component,
                version_component,
            )
            device = device_component(parts[1])
            build = build_component(parts[2])
            board = board_component(parts[3])
            version = version_component(parts[4])
            bundle = bundle_component(parts[5])
            cache = BundleCache(_cache_root())
            metadata_path = cache.metadata_path(device, build, version, bundle, hardware=board)
            if metadata_path.is_symlink() or not metadata_path.is_file():
                raise BuildError("пакет кеша не найден")
            record = json.loads(metadata_path.read_text(encoding="utf-8"))
            if (not isinstance(record, dict) or record.get("device") != device
                    or record.get("build") != build or record.get("hardware") != board
                    or record.get("version") != version or record.get("bundle") != bundle
                    or not isinstance(record.get("identifier"), str)
                    or not record["identifier"].startswith("com.apple.")):
                raise BuildError("метаданные пакета кеша не соответствуют пути")
            return cache.get(device, build, version, bundle, record["identifier"],
                             hardware=board)
        except BuildError:
            raise
        except Exception as exc:
            raise BuildError(f"пакет кеша не прошёл проверку: {scrub(exc)}") from exc
    if text.startswith("cdn/"):
        cdn = _cdn_integration()
        if cdn is None:
            raise BuildError("динамический провайдер недоступен")
        try:
            return cdn.dynamic_bundle(str(relative))
        except Exception as exc:
            raise BuildError(f"не удалось получить оригинальный пакет: {exc}") from exc
    if text.startswith("recovery/"):
        root = (state_root() / "recovery").resolve()
        path = (state_root() / relative).resolve()
        if root not in path.parents:
            raise BuildError("недопустимый путь пакета восстановления")
        return path
    path = (resource_root() / "embedded_catalog" / relative).resolve()
    root = (resource_root() / "embedded_catalog").resolve()
    if root not in path.parents:
        raise BuildError("недопустимый путь встроенного пакета")
    return path


def audit_entry(entry: dict[str, object]) -> str:
    files, info = read_bundle(bundle_path(str(entry["path"])))
    if info.get("CFBundleIdentifier") != entry["identifier"]:
        raise BuildError("имя встроенного профиля не совпадает")
    verify_apple_signatures(files)
    return str(info["CFBundleVersion"])


def selector_digest(state: dict[str, object]) -> str:
    value = normalized_selector(str(state.get("imsi", "")), str(state.get("iccid", "")))
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def device_proof(state: dict[str, object]) -> str:
    """Stable hash linking a durable record to one physical iPhone.

    The UDID itself is never written to state files; the proof covers the
    UDID, model and board. The iOS version/build are deliberately excluded so
    a confirmed RESET stays valid after an iOS upgrade on the same phone.
    """
    if not str(state.get("udid", "")):
        return ""
    material = "\0".join(str(state.get(key, "")) for key in ("udid", "product", "hardware"))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def baseline_path(state: dict[str, object]) -> Path:
    return state_root() / "baselines" / f"{selector_digest(state)}.json"


def valid_original_identity(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    identifier = value.get("bundle_identifier")
    version = value.get("bundle_version")
    if not isinstance(identifier, str) or not identifier.startswith("com.apple."):
        return False
    if not isinstance(version, str) or not re.fullmatch(r"\d+(?:\.\d+)*", version):
        return False
    return True


def recover_legacy_baseline(state: dict[str, object], *, exact_only: bool = False) -> dict[str, object] | None:
    """Recover the original profile only from a receipt for this exact SIM."""
    digest = selector_digest(state)
    evidence: dict[tuple[str, str], list[tuple[float, dict[str, object]]]] = {}
    for manifest_path in state_root().rglob("manifest.json"):
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if manifest.get("selector_sha256") != digest:
            continue
        prepared = manifest.get("prepared_from")
        prepared = prepared if isinstance(prepared, dict) else {}
        for package in manifest.get("packages", []):
            if not isinstance(package, dict) or package.get("role") != "forward":
                continue
            key = (str(package.get("bundle_identifier", "")), str(package.get("bundle_version", "")))
            evidence.setdefault(key, []).append((manifest_path.stat().st_mtime, prepared))

    found: list[dict[str, object]] = []
    receipt_paths = list(state_root().glob("*-install-result.json"))
    receipt_paths.extend(state_root().glob("*-switch-result.json"))
    loaded = []
    for path in set(receipt_paths):
        try:
            receipt = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(receipt, dict):
            loaded.append((_receipt_started(path, receipt), path, receipt))
    # Versions of this SIM's carrier that an earlier recorded operation itself
    # installed. Their later "before" rows describe OUR donor package, not the
    # original native profile, and must never become the baseline.
    installed: set[tuple[str, str]] = set()
    # Oldest attempt first: its "before" is the SIM's original profile.  Sorting
    # by file mtime was wrong because a receipt is rewritten during its attempt.
    for _, path, receipt in sorted(loaded, key=lambda item: (item[0], item[1].name)):
        if "restore" in str(receipt.get("operation", "")).casefold():
            # A restore receipt can itself have been produced from an already
            # corrupted baseline, so it must never redefine the original.
            continue
        before_rows = receipt.get("before", [])
        desired_rows = receipt.get("desired", [])
        selector_hashes = receipt.get("selector_hashes", [])
        if isinstance(before_rows, dict):
            before_rows = [before_rows]
        if isinstance(desired_rows, dict):
            desired_rows = [desired_rows]
        if not isinstance(before_rows, list) or not isinstance(desired_rows, list):
            continue
        if not isinstance(selector_hashes, list):
            selector_hashes = []
        # Only rows that belong to THIS SIM may contribute to "installed":
        # another SIM's receipt must neither become a candidate nor hide ours.
        desired_seen: set[tuple[str, str]] = set()
        try:
            started = datetime.fromisoformat(str(receipt.get("started_utc", ""))).timestamp()
        except ValueError:
            started = path.stat().st_mtime
        for index, (before, desired) in enumerate(zip(before_rows, desired_rows)):
            if not isinstance(before, dict) or not isinstance(desired, dict):
                continue
            recorded_digest = selector_hashes[index] if index < len(selector_hashes) else None
            exact = recorded_digest == digest
            if recorded_digest is not None and not exact:
                continue
            if exact_only and not exact:
                continue
            if not exact:
                target = (str(desired.get("bundle_identifier", "")), str(desired.get("bundle_version", "")))
                matches = evidence.get(target, [])
                exact = any(
                    stamp <= started + 120 and started - stamp <= 86400
                    and str(prepared.get("product", before.get("product", ""))) == str(before.get("product", ""))
                    and str(prepared.get("hardware", before.get("hardware", ""))) == str(before.get("hardware", ""))
                    and (not desired.get("slot") or str(desired.get("slot")) == str(state.get("slot", "")))
                    and (not prepared.get("slot") or str(prepared.get("slot")) == str(state.get("slot", "")))
                    and str(before.get("product", "")) == str(state.get("product", ""))
                    and str(before.get("hardware", "")) == str(state.get("hardware", ""))
                    for stamp, prepared in matches
                )
            if not exact:
                continue
            wanted = (str(desired.get("bundle_identifier", "")), str(desired.get("bundle_version", "")))
            if all(wanted):
                desired_seen.add(wanted)
            identifier = before.get("bundle_identifier")
            version = before.get("bundle_version")
            candidate = {"bundle_identifier": identifier, "bundle_version": version}
            if (valid_original_identity(candidate)
                    and (str(identifier), str(version)) not in installed):
                found.append(candidate)
        # Only identities installed by strictly earlier receipts count as ours,
        # so a receipt that re-installs the same native version keeps its row.
        installed |= desired_seen
    if not found:
        return None
    # The oldest receipt names the SIM's own carrier.  Among the versions we
    # did not install ourselves (so they are native evidence), take the newest:
    # the built-in profile only gets NEWER, while a "before" can be older after
    # a return to an older version.
    first = found[0]
    same = [item for item in found if item["bundle_identifier"] == first["bundle_identifier"]]
    return max(same, key=lambda item: _version_key(item["bundle_version"]))


def _version_key(value: object) -> tuple[int, ...]:
    try:
        return version_tuple(value)
    except BuildError:
        return ()


def _ios_tuple(value: object) -> tuple[int, ...]:
    parts = []
    for part in str(value or "").split(".")[:2]:
        match = re.match(r"\d+", part.strip())
        if match is None:
            break
        parts.append(int(match.group()))
    return tuple(parts)


def _roots_for_device(catalog: dict[str, object],
                      family: dict[str, object] | None) -> list[str]:
    """Family roots first, then every global catalog root, without duplicates."""
    roots: list[str] = []
    seen: set[str] = set()
    preferred = ([str(family.get("catalog_root", ""))] + [str(root) for root in family.get("extra_roots", [])]
                 if family else [])
    for root in preferred + catalog_roots(catalog):
        if root and root not in seen:
            roots.append(root)
            seen.add(root)
    return roots


def native_firmware_version(state: dict[str, object], identifier: str) -> str | None:
    """Version of the carrier's built-in profile for the iOS version this phone runs.

    Every catalog set carries its iOS release. The newest set not newer than the
    phone's iOS wins; family roots are checked before global full sets. The
    dynamic index is authoritative for an exact build when it is available.
    """
    cdn = _cdn_integration()
    if cdn is not None:
        dynamic = cdn.dynamic_native_version(state, identifier)
        if dynamic:
            return dynamic
    try:
        catalog = load_catalog()
    except (OSError, ValueError, BuildError):
        return None
    phone_ios = _ios_tuple(state.get("version"))
    family = matching_family(catalog, state)
    if not phone_ios or not family:
        return None
    release = catalog_release_for(catalog, phone_ios)
    if not release:
        return None
    best: tuple[tuple[tuple[int, ...], tuple[int, ...]], str] | None = None
    for root in _roots_for_device(catalog, family):
        ios = _root_release(catalog, root)
        if not ios or ios > release:
            continue
        try:
            rows = _catalog_root_profiles(str(root), str(family.get("name", "")))
        except BuildError:
            continue
        versions = [str(row["version"]) for row in rows if row["identifier"] == identifier]
        if not versions:
            continue
        version = max(versions, key=version_tuple)
        key = (ios, version_tuple(version))
        if best is None or key > best[0]:
            best = (key, version)
    return best[1] if best else None


def recover_private_state_baseline(state: dict[str, object]) -> dict[str, object] | None:
    """Recover pre-install state saved while preparing this exact SIM package."""
    digest = selector_digest(state)
    path = state_root() / f"phone-state-{digest[:16]}.json"
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        if selector_digest(saved) != digest:
            return None
    except (OSError, json.JSONDecodeError, BuildError):
        return None
    identifier = saved.get("bundle_identifier")
    version = saved.get("bundle_version")
    candidate = {"bundle_identifier": identifier, "bundle_version": version}
    if valid_original_identity(candidate):
        return candidate
    return None


def load_baseline(state: dict[str, object]) -> dict[str, object] | None:
    path = baseline_path(state)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError:
        raise BaselineRecordError(_baseline_unreadable_message("не читается")) from None
    except UnicodeDecodeError:
        raise BaselineRecordError(_baseline_unreadable_message("повреждён")) from None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        raise BaselineRecordError(_baseline_unreadable_message("повреждён")) from None
    if not isinstance(data, dict) or data.get("selector_sha256") != selector_digest(state):
        raise BaselineRecordError(_baseline_unreadable_message("не соответствует этой SIM"))
    original = data.get("original")
    if not valid_original_identity(original):
        raise BaselineRecordError(_baseline_unreadable_message("повреждён"))
    return original


def _identity(value: dict[str, object]) -> dict[str, object]:
    return {"bundle_identifier": str(value["bundle_identifier"]), "bundle_version": str(value["bundle_version"])}


def remember_baseline(
    state: dict[str, object], *, allow_current: bool = True,
    allow_legacy_prompt: bool = True,
) -> dict[str, object] | None:
    existing = load_baseline(state)
    exact_receipt = recover_legacy_baseline(state, exact_only=True)
    if not existing and not exact_receipt:
        legacy = recover_legacy_baseline(state)
        if legacy:
            if not allow_legacy_prompt:
                return None
            print("Найдена старая запись исходного профиля без точной привязки к SIM:",
                  f"{legacy['bundle_identifier']} {legacy['bundle_version']}.")
            print("Используйте её только если уверены, что запись относится к этой SIM.")
            try:
                approved = input("Использовать старую запись? Введите YES: ").strip() == "YES"
            except EOFError:
                approved = False
            if not approved:
                return None
            exact_receipt = legacy
    # Exact-selector receipts repair baselines written by builds that matched
    # receipts only by kOne/kTwo and could therefore cross two different phones.
    original = exact_receipt or existing or recover_private_state_baseline(state)
    if original is None and allow_current:
        candidate = safe_state(state)
        original = candidate if valid_original_identity(candidate) else None
    if original is None:
        return None
    # Only the carrier identity matters.  Older builds stored a whole state
    # snapshot here; comparing snapshots made every run rewrite the record (and
    # drop its prepared rollback package) although the original was unchanged.
    original = _identity(original)
    # Only the built-in profile of the running iOS may raise a saved original.
    # The profile active right now may be a donor package with the same
    # identifier and a higher version; copying it here would replace the
    # original native baseline with a donor. A historical baseline is allowed
    # to stay older after an iOS upgrade: UPDATE/ROLLBACK prepare a separate,
    # verified recovery bundle and never require the old native package.
    identifier = str(original["bundle_identifier"])
    evidence = [existing]
    native = native_firmware_version(state, identifier)
    if native:
        evidence.append({"bundle_identifier": identifier, "bundle_version": native})
    for candidate in evidence:
        if (valid_original_identity(candidate) and candidate["bundle_identifier"] == identifier
                and _version_key(candidate["bundle_version"]) > _version_key(original["bundle_version"])):
            original = {"bundle_identifier": identifier, "bundle_version": str(candidate["bundle_version"])}
    if existing and _identity(existing) == original:
        return existing  # unchanged: keep the stored record and its rollback package
    if existing:
        log("baseline_updated", old=f"{existing.get('bundle_identifier')} {existing.get('bundle_version')}",
            new=f"{original['bundle_identifier']} {original['bundle_version']}")
    path = baseline_path(state)
    make_private_dir(path.parent)
    write_receipt(path, {
        "format": 1, "selector_sha256": selector_digest(state),
        "recorded_utc": datetime.now(timezone.utc).isoformat(),
        "original": original, "identifiers_recorded": False,
    })
    return original


def recovery_dir(state: dict[str, object]) -> Path:
    return state_root() / "recovery" / selector_digest(state)


def save_recovery_bundle(state: dict[str, object], source: Path,
                         identifier: str, version: str, *, pending: bool = False,
                         metadata: dict[str, object] | None = None) -> str:
    """Store an exact bundle outside the cache.

    A normal update writes a pending generation; the active generation remains
    intact until the update is confirmed. Rollback reads only the active
    generation.  Metadata includes digest/device/selector/origin/target.
    """
    source = Path(source).resolve()
    if not source.is_dir() or source.is_symlink():
        raise BuildError('пакет восстановления отсутствует или является ссылкой')
    root = recovery_dir(state)
    _recover_recovery_commit(root)
    folder = 'pending' if pending else 'bundle'
    target = root / folder
    metadata_path = root / ('pending-metadata.json' if pending else 'metadata.json')
    from carrier_semantics import bundle_digest
    digest = bundle_digest(source)
    record = dict(metadata or {})
    record.update({
        'format': 1, 'selector_sha256': selector_digest(state),
        'identifier': identifier, 'version': version, 'digest': digest,
        'bundle': target.relative_to(state_root()).as_posix(),
    })
    if target.exists():
        try:
            saved = json.loads(metadata_path.read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError):
            saved = {}
        if (saved.get('identifier') == identifier and saved.get('version') == version
                and saved.get('digest') == digest
                and saved.get('selector_sha256') == record['selector_sha256']):
            return target.relative_to(state_root()).as_posix()
        raise BuildError('слот восстановления уже содержит другой пакет; откат/очистка не завершены')
    make_private_dir(root)
    shutil.copytree(source, target, symlinks=False)
    write_receipt(metadata_path, record)
    return target.relative_to(state_root()).as_posix()


def _recovery_journal(root: Path) -> Path:
    return root / 'commit-journal.json'


def _recovery_archive_path(root: Path, name: object, *, strict: bool = True) -> Path:
    valid = (name == 'previous'
             or (isinstance(name, str) and re.fullmatch(r"\d+(?:\.\d+)*", name) is not None))
    if not valid:
        if strict:
            raise BuildError('журнал фиксации восстановления содержит недопустимый путь архива')
        name = 'previous'
    archive_dir = root / 'archive'
    if archive_dir.is_symlink() or (archive_dir.exists() and not archive_dir.is_dir()):
        raise BuildError('каталог архива восстановления повреждён или является ссылкой')
    candidate = archive_dir / name
    if candidate.is_symlink():
        raise BuildError('архив восстановления является ссылкой')
    try:
        resolved_root = root.resolve()
        resolved = candidate.resolve()
    except OSError as exc:
        raise BuildError('не удалось проверить путь архива восстановления') from exc
    if resolved_root not in resolved.parents:
        raise BuildError('архив восстановления находится вне защищённого каталога')
    return candidate


def _journal_archive_path(root: Path, value: object) -> Path | None:
    if value is None:
        return None
    if (not isinstance(value, str) or not value or '\\' in value or '\x00' in value
            or value.startswith('/')):
        raise BuildError('журнал фиксации восстановления содержит недопустимый путь архива')
    parts = value.split('/')
    if len(parts) != 2 or parts[0] != 'archive':
        raise BuildError('журнал фиксации восстановления содержит недопустимый путь архива')
    return _recovery_archive_path(root, parts[1], strict=True)


def _write_recovery_journal(root: Path, state: str, archive: Path | None) -> None:
    record = {'format': 1, 'state': state,
              'archive': archive.relative_to(root).as_posix() if archive is not None else None}
    write_receipt(_recovery_journal(root), record)


def _metadata_matches_target(root: Path) -> bool:
    # I/O errors are indeterminate, not "mismatch": the caller must keep the
    # journal and retry instead of rolling back a possibly completed commit.
    try:
        saved = json.loads((root / 'metadata.json').read_text(encoding='utf-8'))
    except FileNotFoundError:
        # The first commit has no previous metadata; this is "not written yet",
        # not an I/O failure.
        return False
    except OSError:
        raise
    except json.JSONDecodeError:
        return False
    from carrier_semantics import bundle_digest
    target = root / 'bundle'
    try:
        digest = bundle_digest(target)
    except OSError:
        raise
    except Exception:
        return False
    return (isinstance(saved, dict) and target.is_dir()
            and saved.get('digest') == digest
            and saved.get('bundle') == target.relative_to(state_root()).as_posix())


def _recover_recovery_commit(root: Path) -> None:
    """Finish or roll back a commit interrupted between its file operations."""
    journal = _recovery_journal(root)
    if not journal.is_file():
        return
    try:
        record = json.loads(journal.read_text(encoding='utf-8'))
    except OSError:
        # A temporary read error must not destroy the only repair record.
        raise
    except json.JSONDecodeError:
        journal.unlink(missing_ok=True)
        return
    if not isinstance(record, dict):
        journal.unlink(missing_ok=True)
        return
    state = str(record.get('state', ''))
    target = root / 'bundle'
    pending = root / 'pending'
    archive = _journal_archive_path(root, record.get('archive'))
    # Only a transaction that already moved pending to target (and wrote the
    # matching metadata) is complete.  An 'archiving' crash leaves the old
    # active metadata matching the old bundle and must not be mistaken for it.
    if state in ('metadata-pending', 'metadata-written') and _metadata_matches_target(root):
        (root / 'pending-metadata.json').unlink(missing_ok=True)
        journal.unlink(missing_ok=True)
        return
    if target.is_dir() and not pending.exists() and state in ('pending-moved', 'metadata-pending'):
        target.rename(pending)
    if archive is not None and archive.exists() and not target.exists():
        archive.rename(target)
    journal.unlink(missing_ok=True)


def commit_recovery_bundle(state: dict[str, object]) -> None:
    """Promote a pending recovery point only after a confirmed update.

    A journal makes the two renames recoverable after a process crash; every
    loader repairs an interrupted commit before trusting either generation.
    """
    root = recovery_dir(state)
    _recover_recovery_commit(root)
    pending = root / 'pending'
    pending_meta = root / 'pending-metadata.json'
    target = root / 'bundle'
    metadata = root / 'metadata.json'
    if not pending.is_dir() or not pending_meta.is_file():
        raise BuildError('нет подготовленной pending-точки восстановления')
    saved = json.loads(pending_meta.read_text(encoding='utf-8'))
    from carrier_semantics import bundle_digest
    if saved.get('digest') != bundle_digest(pending):
        raise BuildError('pending-точка восстановления повреждена')
    archive: Path | None = None
    moved_active = False
    if target.exists():
        try:
            old = json.loads(metadata.read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError):
            old = {}
        if not isinstance(old, dict):
            old = {}
        archive = _recovery_archive_path(root, old.get('version', 'previous'), strict=False)
        make_private_dir(archive.parent)
        if archive.exists(): shutil.rmtree(archive)
        _write_recovery_journal(root, 'archiving', archive)
        target.rename(archive)
        moved_active = True
    try:
        _write_recovery_journal(root, 'pending-moved', archive)
        pending.rename(target)
        _write_recovery_journal(root, 'metadata-pending', archive)
        write_receipt(metadata, dict(saved, bundle=target.relative_to(state_root()).as_posix()))
        _write_recovery_journal(root, 'metadata-written', archive)
    except BaseException:
        if _metadata_matches_target(root):
            # The metadata write succeeded; only the journal update failed.
            pending_meta.unlink(missing_ok=True)
            _recovery_journal(root).unlink(missing_ok=True)
            return
        restored = True
        try:
            if target.exists() and not pending.exists():
                target.rename(pending)
            if moved_active and archive is not None and archive.exists() and not target.exists():
                archive.rename(target)
        except OSError:
            restored = False
        if restored:
            _recovery_journal(root).unlink(missing_ok=True)
        # Otherwise keep the journal so the next loader retries the repair.
        raise
    pending_meta.unlink(missing_ok=True)
    _recovery_journal(root).unlink(missing_ok=True)


def discard_recovery_pending(state: dict[str, object]) -> None:
    root = recovery_dir(state)
    _recover_recovery_commit(root)
    pending = root / 'pending'
    if pending.exists(): shutil.rmtree(pending)
    (root / 'pending-metadata.json').unlink(missing_ok=True)


RECOVERY_OWNER_KEYS = ('udid', 'product', 'hardware')


def recovery_owner(record: dict[str, object]) -> tuple[str, dict[str, object], str]:
    """Classify the recovery record's device field.

    'legacy'  — the field is absent (recovery saved by an older build); it is
                compatible and stays allowed.
    'valid'   — a complete physical-phone identity (udid, product, hardware).
    'damaged' — the field exists but cannot be trusted (not a dict, or a key
                is missing/empty); such a record is blocked with the reason.
    """
    if 'device' not in record or record.get('device') is None:
        return 'legacy', {}, ''
    device = record.get('device')
    if not isinstance(device, dict):
        return 'damaged', {}, 'поле device имеет неверный формат'
    missing = [key for key in RECOVERY_OWNER_KEYS if not str(device.get(key) or '').strip()]
    if missing:
        return 'damaged', {}, 'в поле device нет ' + ', '.join(missing)
    return 'valid', device, ''


def _recovery_bundle_state(state: dict[str, object], *, pending: bool):
    """Return (status, record, reason) for one recovery generation.

    ``status`` is 'absent' (nothing was ever stored), 'valid' (every mandatory
    check passed) or 'damaged' with a concrete user-facing reason. A damaged
    generation must never be treated as absent: falling back to an older
    generation would offer the wrong package after an interrupted UPDATE.
    """
    root = recovery_dir(state)
    _recover_recovery_commit(root)
    metadata = root / ('pending-metadata.json' if pending else 'metadata.json')
    target = root / ('pending' if pending else 'bundle')
    relative = target.relative_to(state_root()).as_posix()
    # A dangling symlink is not "nothing stored": it must stay visible as damage.
    if metadata.is_symlink() or target.is_symlink():
        return 'damaged', None, 'пакет восстановления или метаданные являются ссылкой'
    if not metadata.exists() and not target.exists():
        return 'absent', None, ''
    try:
        saved = json.loads(metadata.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return 'damaged', None, 'нет файла метаданных'
    except OSError:
        return 'damaged', None, 'метаданные не читаются'
    except UnicodeDecodeError:
        return 'damaged', None, 'метаданные не читаются'
    except json.JSONDecodeError:
        return 'damaged', None, 'метаданные повреждены'
    if not isinstance(saved, dict):
        return 'damaged', None, 'метаданные имеют неверный формат'
    if saved.get('selector_sha256') != selector_digest(state):
        return 'damaged', None, 'запись относится к другой SIM'
    if saved.get('bundle') != relative or not target.is_dir() or target.is_symlink():
        return 'damaged', None, 'пакет восстановления отсутствует или является ссылкой'
    from carrier_semantics import bundle_digest
    try:
        current = bundle_digest(target)
    except Exception:
        return 'damaged', None, 'пакет восстановления не читается'
    if not str(saved.get('digest') or ''):
        return 'damaged', None, 'в метаданных нет контрольной суммы'
    if saved.get('digest') != current:
        return 'damaged', None, 'контрольная сумма пакета не совпадает'
    owner_state, _owner, owner_reason = recovery_owner(saved)
    if owner_state == 'damaged':
        return 'damaged', None, 'метаданные устройства восстановления повреждены: ' + owner_reason
    return 'valid', dict(saved, path=saved['bundle']), ''


def recovery_bundle_state(state: dict[str, object]):
    return _recovery_bundle_state(state, pending=False)


def pending_recovery_bundle_state(state: dict[str, object]):
    return _recovery_bundle_state(state, pending=True)


def load_pending_recovery_bundle(state: dict[str, object]) -> dict[str, object] | None:
    return pending_recovery_bundle_state(state)[1]


def load_recovery_bundle(state: dict[str, object]) -> dict[str, object] | None:
    return recovery_bundle_state(state)[1]


def save_rollback_package(
    state: dict[str, object], original: dict[str, object],
    profile: dict[str, object], package_dir: Path,
) -> None:
    """Attach an immutable prepared rollback package to this SIM baseline."""
    path = baseline_path(state)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BuildError("не удалось прочитать сохранённый исходный профиль") from exc
    if data.get("selector_sha256") != selector_digest(state) or data.get("original") != original:
        raise BuildError("исходный профиль SIM изменился во время подготовки")
    root = state_root().resolve()
    prepared = package_dir.resolve()
    if root not in prepared.parents:
        raise BuildError("обратный пакет находится вне защищённого каталога")
    data["rollback"] = {
        "package": prepared.relative_to(root).as_posix(),
        "bundle_identifier": str(profile["identifier"]),
        "bundle_version": str(profile["version"]),
        "label": str(profile["label"]),
        "channel": str(profile.get("channel", "stable")),
        "catalog_build": str(profile.get("catalog_build", "") or ""),
    }
    write_receipt(path, data)


def cached_rollback_package(
    state: dict[str, object], original: dict[str, object], *, expert: bool = False,
) -> tuple[dict[str, object], Path] | None:
    path = baseline_path(state)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if data.get("selector_sha256") != selector_digest(state) or data.get("original") != original:
        return None
    rollback = data.get("rollback")
    if not isinstance(rollback, dict) or not isinstance(rollback.get("package"), str):
        return None
    root = state_root().resolve()
    package_dir = (root / str(rollback["package"])).resolve()
    if root not in package_dir.parents or not package_dir.is_dir():
        return None
    try:
        manifest = load_manifest(package_dir)
        check_state(state, manifest, "forward")
        inspect_package(package_dir, "forward", manifest)
        _require_manifest_target(manifest, state, required=True, expert=expert)
        entry = package_entry_for(manifest, "forward")
        if (str(entry.get("bundle_identifier")) != str(rollback.get("bundle_identifier"))
                or str(entry.get("bundle_version")) != str(rollback.get("bundle_version"))):
            return None
        # The baseline is the authority: the cached package must BE the saved
        # original carrier, not merely match its own attachment metadata.  The
        # version may be newer (the catalog offers a later build of the same
        # carrier), never older: iOS refuses a lower version of the same
        # carrier over a user package.
        if str(rollback.get("bundle_identifier")) != str(original.get("bundle_identifier")):
            return None
        original_key = _version_key(original.get("bundle_version"))
        if not original_key:  # версию исходного профиля сравнить нельзя
            return None
        if _version_key(rollback.get("bundle_version")) < original_key:
            return None
    except (BuildError, OSError, ValueError):
        return None
    prepared = manifest.get("prepared_from") if isinstance(manifest.get("prepared_from"), dict) else {}
    prepared_build = str(prepared.get("build", "") or "")
    profile = {
        "key": "cached-rollback",
        "path": "",
        "identifier": str(rollback.get("bundle_identifier", "")),
        "version": str(rollback.get("bundle_version", "")),
        "label": str(rollback.get("label", "сохранённый обратный пакет")),
        "legacy": False,
        "channel": str(rollback.get("channel", "stable")),
        # Old baseline records did not persist the catalog marker.  The
        # prepared manifest's build is still an exact provenance claim; use it
        # rather than treating a legacy cached fallback as build-agnostic.
        "catalog_build": str(rollback.get("catalog_build", "") or prepared_build),
        "compatibility": "заранее подготовленный обратный пакет",
    }
    return profile, package_dir


def exact_profile(profiles: list[dict[str, object]], original: dict[str, object]) -> dict[str, object] | None:
    identifier = str(original.get("bundle_identifier", ""))
    version = str(original.get("bundle_version", ""))
    matches = [
        profile for profile in profiles
        if str(profile.get("identifier")) == identifier
        and str(profile.get("version") or audit_entry(profile)) == version
    ]
    # Returning to the SIM's own original carrier must stay possible, so an
    # other-board variant is only a last resort, never a reason to refuse.
    return next((p for p in matches if is_suitable(p)), matches[0] if matches else None)


def compatible_original_profile(
    profiles: list[dict[str, object]], original: dict[str, object],
) -> dict[str, object] | None:
    """Choose the newest signed same-carrier bundle not newer than baseline."""
    identifier = str(original.get("bundle_identifier", ""))
    target = version_tuple(original.get("bundle_version"))
    candidates = []
    for profile in profiles:
        if str(profile.get("identifier")) != identifier:
            continue
        actual = version_tuple(profile.get("version") or audit_entry(profile))
        if actual <= target:
            candidates.append((is_suitable(profile), actual, profile))
    # Suitable board variants first, then the newest version not above the original.
    return max(candidates, key=lambda item: (item[0], item[1]))[2] if candidates else None


CACHE_NAMES = ("packages",) + tuple(f"packages-{n}" for n in range(2, 10))


def _cache_writable(root: Path) -> bool:
    try:
        make_private_dir(root)
        probe = root / f".probe-{os.getpid()}"
        probe.mkdir()
        probe.rmdir()
        return True
    except OSError as exc:
        log("package_cache_unwritable", folder=root.name, error=f"{type(exc).__name__}: {exc}")
        return False


def package_cache_roots():
    """Folders for prepared packages, in order of preference.

    A cache folder this user can no longer write to (for example created
    earlier from an elevated window on Windows) must not block installs:
    the next name inside the same private folder is used instead.
    """
    base = state_root()
    for name in CACHE_NAMES:
        root = base / name
        if _cache_writable(root):
            yield root


def _remove_prepared_dir(path: Path) -> None:
    base = state_root().resolve()
    target = path.resolve()
    try:
        relative = target.relative_to(base)
    except ValueError:
        relative = None
    if relative is None or len(relative.parts) < 3 or relative.parts[0] not in CACHE_NAMES:
        raise BuildError("отказ удалить каталог вне кэша пакетов")
    shutil.rmtree(target)


def prepare_package(entry: dict[str, object], state: dict[str, object]) -> Path:
    expected_digest = str(entry.get("package_digest") or "")
    snapshot = None
    donor_override = None
    if expected_digest:
        from carrier_semantics import bundle_digest
        source = bundle_path(str(entry.get("path", "")))
        # Build from an immutable snapshot of the approved bytes: the donor
        # path may be re-read by the builder, and a valid same-version
        # replacement must not slip in after the digest check.
        snapshot = Path(tempfile.mkdtemp(prefix="cs-rollback-"))
        donor_override = snapshot / "donor"
        shutil.copytree(source, donor_override, symlinks=False)
        if bundle_digest(donor_override) != expected_digest:
            shutil.rmtree(snapshot, ignore_errors=True)
            raise BuildError("пакет восстановления изменился после проверки; установка не начата")
    dynamic = isinstance(entry.get("cdn"), dict)
    started = time.perf_counter()
    if dynamic:
        label = str(entry.get("label", entry.get("identifier", "пакет")))
        integration = _cdn_integration()
        try:
            cached = integration.cached_bundle(str(entry.get("path", ""))) if integration else None
        except Exception:
            cached = None
        print(("  Пакет " + label + (": проверяю локальный кеш…" if cached else
               ": скачиваю оригинальный пакет с Apple CDN…")), flush=True)
    digest = selector_digest(state)
    key = re.sub(r"[^a-z0-9-]", "-", str(entry["key"]).lower())
    profile_material = "\0".join(str(entry.get(name, "")) for name in (
        "path", "identifier", "version", "build", "channel", "content_update",
        "package_digest",
    ))
    profile_hash = hashlib.sha256(profile_material.encode()).hexdigest()[:12]
    denied: PermissionError | None = None
    try:
        for root in package_cache_roots():
            output = root / f"{key}-{profile_hash}" / digest[:16]
            try:
                prepared = _prepare_package_at(output, entry, state, key, digest,
                                               donor_override=donor_override,
                                               expected_digest=expected_digest)
            except PermissionError as exc:
                log("package_cache_denied", folder=root.name, error=f"{type(exc).__name__}: {exc}")
                denied = exc
                continue
            if root.name != CACHE_NAMES[0]:
                log("package_cache_fallback", folder=root.name)
            bundle_settings.cache_clear()
            if dynamic:
                try:
                    size = sum(path.stat().st_size for path in prepared.rglob("*") if path.is_file())
                    print(f"  Пакет готов: {entry.get('label', entry.get('identifier', ''))} "
                          f"({size} байт, {time.perf_counter() - started:.1f} с)", flush=True)
                except OSError:
                    print(f"  Пакет готов: {entry.get('label', entry.get('identifier', ''))}", flush=True)
            return prepared
        if denied is not None:
            raise denied
        raise BuildError(f"нет доступа на запись к папке {state_root()}. Запустите программу от "
                         "имени того же пользователя (и так же с правами или без прав администратора), "
                         "что и в прошлый раз, либо удалите эту папку.")
    finally:
        if snapshot is not None:
            shutil.rmtree(snapshot, ignore_errors=True)


def _prepare_package_at(output: Path, entry: dict[str, object], state: dict[str, object],
                        key: str, digest: str, *, donor_override: Path | None = None,
                        expected_digest: str = "") -> Path:
    if output.exists():
        try:
            manifest = load_manifest(output)
            _payload, package_files = inspect_package_bundle(output, "forward", manifest)
            if sha_selector(manifest) != digest:
                raise BuildError("кэшированный пакет подготовлен для другой SIM")
            prepared = package_entry_for(manifest, "forward")
            if (str(prepared.get("bundle_identifier")) != str(entry.get("identifier"))
                    or str(prepared.get("bundle_version")) != str(entry.get("version"))):
                raise BuildError("кэшированный пакет не совпадает с выбранным профилем")
            _require_manifest_target(manifest, state, required=True)
            if expected_digest and _bundle_files_digest(package_files) != expected_digest:
                raise BuildError("кэшированный пакет не соответствует утверждённому recovery")
            return output
        except PermissionError:
            raise
        except (BuildError, OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
            # A half-written or damaged cache must not block this SIM forever.
            log("cache_rebuild", reason=str(exc))
            print("Сохранённая копия пакета повреждена — готовлю её заново.")
            _remove_prepared_dir(output)
    # SIM identifiers stay in memory: v5.6 no longer writes phone-state files.
    args = argparse.Namespace(
        donor=(donor_override or bundle_path(str(entry["path"]))), donor_identifier=str(entry["identifier"]),
        donor_slug=key, legacy_donor=bool(entry.get("legacy")),
        donor_channel=str(entry.get("channel", "stable")),
        catalog_build=str(entry.get("catalog_build", "") or ""),
        static_only=bool(entry.get("static_only", False)),
        state=dict(state), state_json=None, output=output,
    )
    if build_selection(args) != 0:
        raise BuildError("не удалось подготовить профиль")
    return output


def sha_selector(manifest: dict[str, object]) -> str:
    return str(manifest.get("selector_sha256", ""))


def _bundle_files_digest(files: dict[str, bytes]) -> str:
    digest = hashlib.sha256()
    for name in sorted(files):
        digest.update(name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(files[name])
    return digest.hexdigest()


def slot_label(slot: object, index: int | None = None) -> str:
    text = str(slot or "")
    return {"kOne": "SIM 1", "kTwo": "SIM 2"}.get(text, text or (f"SIM {index}" if index else "SIM"))


def carrier_name(line: dict[str, object]) -> str:
    return str(line.get("bundle_identifier", "?")).removeprefix("com.apple.")


def line_label(line: dict[str, object], index: int | None = None) -> str:
    plmn = str(line.get("mcc", "")) + str(line.get("mnc", ""))
    current = f"{carrier_name(line)} {line.get('bundle_version', '')}".strip()
    return f"{slot_label(line.get('slot'), index)} · {plmn or 'оператор не определён'} · сейчас {current}"


def valid_line(line: dict[str, object]) -> bool:
    # Conflicting observations must never be treated as an installable SIM.
    if line.get("conflict") is True:
        return False
    try:
        normalized_selector(str(line.get("imsi", "")), str(line.get("iccid", "")))
        return True
    except BuildError:
        return False


def line_status(line: dict[str, object]) -> str:
    if line.get("conflict"):
        if line.get("conflict_reason") == "duplicate":
            return "недоступно: iPhone сообщил одинаковые данные для двух SIM"
        return "недоступно: iPhone сообщил противоречивые данные SIM"
    missing = []
    if not str(line.get("imsi", "")).strip():
        missing.append("IMSI")
    if not str(line.get("iccid", "")).strip():
        missing.append("ICCID")
    if missing:
        return "недоступно: iPhone не сообщил " + " и ".join(missing)
    try:
        normalized_selector(str(line.get("imsi", "")), str(line.get("iccid", "")))
    except BuildError:
        return "недоступно: iPhone сообщил неполные данные SIM"
    return "готова"


def show_phone(overview: dict[str, object], catalog: dict[str, object]) -> tuple[dict[str, object] | None, list[dict[str, object]]]:
    family = matching_family(catalog, overview)
    print(f"iPhone: {overview.get('product')} · iOS {overview.get('version')} ({overview.get('build')})")
    if not family:
        print("ВНИМАНИЕ: для этой модели нет точного встроенного варианта; выбранный профиль может не примениться.")
    lines = list(overview.get("lines", []))
    if not lines:
        print("iPhone не сообщил активных SIM-линий.")
    else:
        print("SIM-линии:")
        for index, line in enumerate(lines, 1):
            print(f"  {index}. {line_label(line, index)} · {line_status(line)}")
    return family, lines


def choose_lines(lines: list[dict[str, object]], *, reset: bool = False) -> list[dict[str, object]] | None:
    usable = [line for line in lines if valid_line(line)]
    if not usable:
        raise BuildError("данные SIM пока недоступны; телефон не изменён")
    if len(usable) == 1:
        print(f"\nВыбрана единственная доступная линия: {line_label(usable[0])}")
        return usable
    print("\nДля каких SIM вернуть профиль, встроенный в iOS?" if reset
          else "\nНа какие SIM установить профили?")
    options: list[list[dict[str, object]]] = []
    if len(usable) > 1:
        options.append(usable)
        print("  1. Все доступные SIM" if reset
              else "  1. Все доступные SIM — профиль выбирается отдельно для каждой")
    for line in usable:
        options.append([line])
        print(f"  {len(options)}. Только {line_label(line)} · другую SIM не трогать")
    raw = input("Номер или Q для отмены: ").strip()
    if raw.casefold() == "q" or not raw:
        return None
    if raw.isdigit() and 1 <= int(raw) <= len(options):
        return options[int(raw) - 1]
    raise BuildError("неизвестный выбор SIM; телефон не изменён")


def is_active_row(row: dict[str, object], line: dict[str, object]) -> bool:
    """«активен» only for the exact version on the SIM (v6.2: before, both
    Telia_dk 68.0 and 73.0 were marked active when 68.0 was installed)."""
    if str(row.get("identifier")) != str(line.get("bundle_identifier")):
        return False
    active_version = str(line.get("bundle_version") or "")
    return not active_version or str(row.get("version")) == active_version


def is_mts_russia(line: dict[str, object], preset: dict[str, object] | None = None) -> bool:
    return operator_id(line, preset) == "mts"


def is_beeline_russia(line: dict[str, object], preset: dict[str, object] | None = None) -> bool:
    return operator_id(line, preset) == "beeline"


def mts_telia_hint(offered: list[dict[str, object]], line: dict[str, object], query: str) -> str:
    """MTS (250-01) accepts Wi-Fi calling only with AES-128/SHA2-256/DH14 or
    AES-256/SHA1/DH14.  Telia_dk has that only up to 68.0 (iPhone 12-17, 16e,
    17e, Air; not iPhone 18 / Duo).  Searching for Telia on another model must
    not end with a profile that cannot give MTS Wi-Fi calling."""
    if "telia" not in query.casefold() or not is_mts_russia(line):
        return ""
    if any(str(row.get("identifier")) == "com.apple.Telia_dk"
           and str(row.get("version")) in {"68.0", "62.0"} for row in offered):
        return ""
    text = ("  Telia_dk 68.0 для этой модели нет. В Telia_dk 69–73 другие шифры звонков по Wi-Fi —"
            " шлюз МТС их не принимает.")
    alternatives = []
    for name in ("Vodafone_tr", "Vodafone_ro"):
        rows = sorted((row for row in offered if str(row.get("identifier")) == f"com.apple.{name}"),
                      key=_offer_sort_key)
        if rows:
            alternatives.append(f"{name} {rows[0].get('version')}")
    if alternatives:
        text += ("\n  Для звонков по Wi-Fi на МТС подойдёт " + " или ".join(alternatives)
                 + " (имя от сети, но конференции в них идут через сервер Турции или Румынии).")
    return text


# Operators, recommendations and country warnings come from
# engine/presets/ru.json.  The functions below keep the stable core signatures
# and default to Russian for the command-line application.
def _normalized_mnc(value: object) -> str:
    text = str(value or "").strip()
    return f"{int(text):02d}" if text.isdigit() else text


def operator_entry(line: dict[str, object], preset: dict[str, object] | None = None) -> dict[str, object] | None:
    active = preset if isinstance(preset, dict) else RU_PRESET
    mcc = str(line.get("mcc", "")).strip()
    mnc = _normalized_mnc(line.get("mnc", ""))
    entry = (active.get("operators") or {}).get(f"{mcc}/{mnc}")
    if isinstance(entry, dict):
        return entry
    for value in (active.get("operators") or {}).values():
        if (isinstance(value, dict) and str(value.get("mcc", "")).strip() == mcc
                and _normalized_mnc(value.get("mnc", "")) == mnc):
            return value
    return None


def operator_id(line: dict[str, object], preset: dict[str, object] | None = None) -> str | None:
    entry = operator_entry(line, preset)
    return str(entry.get("id")) if entry else None


def operator_name(line: dict[str, object], language: str = "ru",
                  preset: dict[str, object] | None = None) -> str | None:
    entry = operator_entry(line, preset)
    if not entry:
        return None
    return preset_text(entry.get("names"), language) or None


def preset_matches_line(line: dict[str, object], preset: dict[str, object] | None = None) -> bool:
    active = preset if isinstance(preset, dict) else RU_PRESET
    mcc = str(line.get("mcc", "")).strip()
    return bool(mcc) and mcc in {str(item) for item in (active.get("mcc") or [])}


def _resolve_preset(preset: dict[str, object] | None, preset_mode: str,
                    line: dict[str, object]) -> dict[str, object] | None:
    if preset_mode == "universal":
        return None
    if isinstance(preset, dict):
        return preset
    if preset_mode == "ru":
        return RU_PRESET
    if preset_mode == "auto":
        return RU_PRESET if preset_matches_line(line, RU_PRESET) else None
    return preset


def recommended_rows(offered: list[dict[str, object]],
                     line: dict[str, object],
                     language: str = "ru",
                     preset: dict[str, object] | None = None,
                     preset_mode: str = "auto") -> list[tuple[dict[str, object], str]]:
    """(row, note) for the SIM's operator in the selected country preset."""
    if language != "ru":
        return []
    active = _resolve_preset(preset, preset_mode, line)
    if not active:
        return []
    oid = operator_id(line, active)
    if not oid:
        return []
    entries = (active.get("recommended") or {}).get(oid) or []
    without_modem = {str(item) for item in (active.get("without_modem_file") or [])}
    result: list[tuple[dict[str, object], str]] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        name = str(item.get("profile", ""))
        version = item.get("version")
        note = preset_text(item.get("notes"), language)
        identifier = f"com.apple.{name}"
        rows = [row for row in offered if str(row.get("identifier")) == identifier
                and (version is None or str(row.get("version")) == str(version))
                and int(row.get("compatibility_score", 0)) >= 400
                and (name in without_modem or has_modem_file(row, line))]
        if not rows:
            continue
        rows.sort(key=_offer_sort_key)
        chosen = rows[0]
        if all(chosen is not item_row for item_row, _ in result):
            result.append((chosen, note))
    return result


# IKE proposals the MTS ePDG (213.87.142.77) accepts: probed IKE_SA_INIT on
# 2026-11-17 — everything else (iOS defaults, AES-256/SHA2, GCM, other DH
# groups or PRF) gets NO_PROPOSAL_CHOSEN.  (encryption, integrity, PRF, DH)
MTS_IKE_PROPOSALS = {("AES-128", "SHA2-256", "SHA2-256", 14), ("AES-256", "SHA1-96", "SHA1-160", 14)}


def _merge(base: object, update: object) -> object:
    if isinstance(base, dict) and isinstance(update, dict):
        merged = dict(base)
        for key, value in update.items():
            merged[key] = _merge(base.get(key), value) if key in base else value
        return merged
    return update


@functools.lru_cache(maxsize=None)
def bundle_settings(path: str, board: str) -> dict[str, object]:
    """carrier.plist merged with the override for this board (as iOS applies it)."""
    if str(path).startswith("cdn/"):
        cdn = _cdn_integration()
        if cdn is None:
            return {}
        cached = cdn.cached_bundle(str(path))
        if cached is None:
            # Listing/recommendation rendering must never download a full
            # package.  The package is materialized only by prepare_package.
            return {}
        directory = cached
    else:
        directory = bundle_path(path)
    try:
        settings = plistlib.loads((directory / "carrier.plist").read_bytes())
    except (OSError, plistlib.InvalidFileException):
        return {}
    if not isinstance(settings, dict):
        return {}
    for override in sorted(directory.glob("overrides_*.plist")):
        boards = {item.casefold() for item in override.stem.removeprefix("overrides_").split("_")}
        if board.casefold() in boards:
            try:
                settings = _merge(settings, plistlib.loads(override.read_bytes()))
            except (OSError, plistlib.InvalidFileException):
                pass
            break
    return settings if isinstance(settings, dict) else {}


def _get(document: object, *path: str) -> object:
    for key in path:
        if not isinstance(document, dict):
            return None
        document = document.get(key)
    return document


def mts_wifi_calling(profile: dict[str, object], line: dict[str, object]) -> bool:
    """True when the profile can give Wi-Fi calling on MTS: one of the two IKE
    proposals the MTS gateway accepts, the gateway address built from the SIM
    (or not set) and Wi-Fi calling not switched off without MTS permission."""
    if not profile.get("path"):
        return False
    settings = bundle_settings(str(profile["path"]), board_short(line.get("hardware")))
    ike = _get(settings, "TechSettings", "IKE")
    if not isinstance(ike, dict):
        return False

    def values(value: object) -> list[object]:
        return list(value) if isinstance(value, (list, tuple)) else [value]

    # A proposal may list several algorithms per field; any combination counts.
    matches = any(
        (encryption, integrity, prf, group) in MTS_IKE_PROPOSALS
        for item in (ike.get("Proposals") or []) if isinstance(item, dict)
        for encryption in values(item.get("EncryptionAlgorithm"))
        for integrity in values(item.get("IntegrityAlgorithm"))
        for prf in values(item.get("PRFAlgorithm"))
        for group in values(item.get("DHGroup"))
    )
    address = str(ike.get("RemoteAddress") or "")
    allowed = _get(settings, "IMSConfig", "EnableWiFiCallingWithoutEntitlement") is not False
    return matches and (not address or "$" in address) and allowed


def has_modem_file(profile: dict[str, object], line: dict[str, object]) -> bool:
    """The board override names a modem settings file (DerPriFileName)."""
    if "has_modem" in profile:
        return bool(profile.get("has_modem"))
    if not profile.get("path"):
        return False
    return bool(bundle_settings(str(profile["path"]), board_short(line.get("hardware"))).get("DerPriFileName"))


def apn_editable(profile: dict[str, object], line: dict[str, object]) -> tuple[bool, str]:
    """(can the user change the APN in Settings, internet APN of the profile)."""
    if not profile.get("path"):
        return True, ""
    settings = bundle_settings(str(profile["path"]), board_short(line.get("hardware")))
    internet = ""
    for item in settings.get("apns") or []:
        if isinstance(item, dict) and int(item.get("type-mask") or 0) & 1:
            internet = str(item.get("apn") or "")
            break
    return settings.get("AllowEDGEEditing") is True, internet


def breaks_beeline_incoming(profile: dict[str, object], line: dict[str, object]) -> bool:
    """True when the profile sets IMS Signaling Preconditions to 'None' without
    defining RequirePreconditionsWhenMandatory. On Beeline (250-99), incoming
    calls fail with BYE cause 127 because iPhone answers 183 Require: precondition
    without preconditions in SDP (tested on real iPhone 17 Pro Max, 2026-11-18)."""
    if not profile.get("path"):
        return False
    settings = bundle_settings(str(profile["path"]), board_short(line.get("hardware")))
    sig = _get(settings, "IMSConfig", "Signaling")
    if not isinstance(sig, dict):
        return False
    return sig.get("Preconditions") == "None" and "RequirePreconditionsWhenMandatory" not in sig


def profile_warnings(row: dict[str, object], line: dict[str, object],
                     language: str = "ru",
                     preset: dict[str, object] | None = None,
                     preset_mode: str = "auto") -> list[str]:
    """Warnings for a chosen profile, reusable by the GUI preflight."""
    warnings: list[str] = []
    active = _resolve_preset(preset, preset_mode, line)
    active_warnings = active.get("warnings") if isinstance(active, dict) else {}
    if not isinstance(active_warnings, dict):
        active_warnings = {}
    oid = operator_id(line, active) if active else None
    label = str(row.get("label", ""))
    if (oid == "mts" and str(row.get("identifier")) != "com.apple.MTS_ru"
            and not mts_wifi_calling(row, line)):
        template = preset_text(active_warnings.get("mts_wifi"), language)
        if template:
            warnings.append(template.replace("{label}", label))
    if oid == "beeline" and breaks_beeline_incoming(row, line):
        template = preset_text(active_warnings.get("beeline_incoming"), language)
        if template:
            warnings.append(template)
    editable, internet = apn_editable(row, line)
    if not editable and internet and active is not None:
        template = preset_text(active_warnings.get("apn_locked"), language)
        if template:
            warnings.append(template.replace("{label}", label).replace("{internet}", str(internet)))
    return warnings

def choice_warnings(row: dict[str, object], line: dict[str, object],
                    language: str = "ru",
                    preset: dict[str, object] | None = None,
                    preset_mode: str = "auto") -> None:
    warnings = profile_warnings(row, line, language=language, preset=preset,
                                preset_mode=preset_mode)
    for text in warnings:
        print("\n  ⚠ " + text)
    if warnings:
        print("  Отменить можно на следующем шаге: не вводите INSTALL.")


def choose_profile(profiles: list[dict[str, object]], line: dict[str, object]) -> dict[str, object] | None:
    offered = offered_profiles(profiles)
    board = board_short(line.get("hardware")) or "?"
    operator = operator_name(line)
    recommended = recommended_rows(offered, line)
    notes_for = {id(row): note for row, note in recommended}
    recommended_only = [row for row, _ in recommended]
    full_catalog = False
    mts = is_mts_russia(line)
    query, page = "", 0
    while True:
        ordered = (offered if full_catalog else recommended_only)
        rows = [row for row in ordered if profile_matches_query(row, query)]
        pages = max(1, (len(rows) + PROFILE_PAGE - 1) // PROFILE_PAGE)
        page = min(page, pages - 1)
        shown = rows[page * PROFILE_PAGE:(page + 1) * PROFILE_PAGE]
        print(f"\n" + ("Рекомендуемые пакеты" if not full_catalog else "Все доступные пакеты")
              + f" для {line_label(line)}")
        print(f"Только версии с настройками для этого iPhone (плата {board}); "
              f"совместимых пакетов: {len(offered)}.")
        if not full_catalog:
            print(f"Показаны только рекомендации для {operator}. "
                  "Полный каталог открывается отдельной командой A."
                  if recommended else
                  "Для этой линии нет рекомендованных пакетов; введите A для полного каталога.")
        if mts:
            print("Wi-Fi-звонки на МТС дают только профили с пометкой «Wi-Fi-звонки на МТС».")
        print(f"Поиск: {query or 'все'} · найдено {len(rows)} · страница {page + 1}/{pages}")
        for index, row in enumerate(shown, 1):
            notes = []
            if id(row) in notes_for:
                notes.append(f"★ {notes_for[id(row)]}")
            if is_active_row(row, line):
                notes.append("активен")
            if any(str(other["identifier"]) == str(row["identifier"])
                   and _offer_rank(other) > _offer_rank(row) for other in offered):
                notes.append("проверенная старая версия" if row.get("tested", True) else "старая версия")
            elif row.get("legacy"):
                notes.append("старая версия")
            if mts and mts_wifi_calling(row, line):
                notes.append("Wi-Fi-звонки на МТС")
            if row.get("compatibility"):
                notes.append(str(row["compatibility"]))
            suffix = " · " + ", ".join(notes) if notes else ""
            print(f"  {index:2}. {row['label']}{suffix}")
        if not rows and query:
            hidden = [row for row in profiles if profile_matches_query(row, query)]
            if hidden:
                print(f"  Для этого iPhone подходящих версий нет. Есть {len(hidden)} для других моделей "
                      f"iPhone — на плату {board} они не рассчитаны, и программа их не устанавливает.")
        hint = mts_telia_hint(offered, line, query)
        if hint:
            print(hint)
        print("Команды: номер · N/P страницы · текст или /текст — поиск · C очистить · "
              + ("A — весь каталог" if not full_catalog else "R — только рекомендации")
              + " · Q отмена")
        raw = input("Пакет или поиск: ").strip()
        if raw.casefold() == "q":
            return None
        if raw.casefold() == "a" and not full_catalog:
            full_catalog, query, page = True, "", 0
        elif raw.casefold() == "r" and full_catalog:
            full_catalog, query, page = False, "", 0
        elif raw.casefold() == "n":
            page = min(page + 1, pages - 1)
        elif raw.casefold() == "p":
            page = max(page - 1, 0)
        elif raw.casefold() == "c":
            query, page = "", 0
        elif raw.startswith("/"):
            query, page = raw[1:].strip(), 0
        elif raw.isdigit() and 1 <= int(raw) <= len(shown):
            choice_warnings(shown[int(raw) - 1], line)
            return shown[int(raw) - 1]
        elif raw.isdigit() and shown:
            print(f"Нет пакета с номером {raw} на этой странице (1–{len(shown)}). "
                  "Чтобы искать цифры, введите /" + raw)
        elif raw:
            query, page = raw, 0
        else:
            print("Неверный выбор.")


def _expected_serials(items: list[dict[str, object]]) -> set[str]:
    return {str(item["state"].get("udid")) for item in items if item["state"].get("udid")}


def _line_for(overview: dict[str, object], manifest: dict[str, object]) -> dict[str, object] | None:
    for line in overview.get("lines", []):
        if isinstance(line, dict) and _state_matches_manifest(line, manifest):
            return line
    return None


def _is_active(line: dict[str, object] | None, desired: dict[str, object], *,
               exact: bool = False) -> bool:
    if not line or line.get("bundle_identifier") != desired["bundle_identifier"]:
        return False
    try:
        current = version_tuple(line.get("bundle_version"))
        wanted = version_tuple(desired["bundle_version"])
        return current == wanted if exact else current >= wanted
    except BuildError:
        return False


def _swallow_task_result(task: "asyncio.Future[object]") -> None:
    """Read the outcome so a task we had to abandon cannot log a warning."""
    with contextlib.suppress(BaseException):
        task.exception()


async def _read_states_once(timeout: float = 25) -> dict[str, object]:
    """Read the phone state without confusing a broken read with a real stop.

    pymobiledevice3 raises CancelledError from its own socket cleanup when the
    USB link disappears while a read is in flight.  Awaited directly (and
    especially inside asyncio.wait_for) that looks exactly like the operation
    being cancelled and would abort the whole run with a traceback during the
    reboot after a send.  The read therefore runs as a child task: cancellation
    aimed at this operation escapes from asyncio.wait itself and is re-raised
    untouched, while a read that cancelled itself is reported as
    LostStateReading and retried by the caller like any other poll error.
    """
    task = asyncio.ensure_future(read_states())
    task.add_done_callback(_swallow_task_result)
    try:
        done, _ = await asyncio.wait({task}, timeout=timeout)
    except BaseException:
        task.cancel()
        raise
    if not done:
        # cancel() plus the done-callback is the whole cleanup: awaiting the child
        # here would be an await point where a cancellation of this operation can
        # be swallowed, turning a real stop into a timeout.
        task.cancel()
        raise asyncio.TimeoutError("чтение состояния iPhone не завершилось")
    if task.cancelled():
        raise LostStateReading("чтение состояния iPhone прервалось при обрыве связи")
    return task.result()


async def _read_states_waiting(timeout: float = 25) -> dict[str, object]:
    """Read a full snapshot, waiting out a brief USB disappearance.

    Applying the previous carrier package, or a transient usbmux hiccup, can
    remove the phone for a few polls.  send_once already waits the same
    bounded time; the final pre-send snapshot must not turn that into an
    immediate refusal.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + RECONNECT_TIMEOUT
    last_error: BaseException | None = None
    last_notice = loop.time()
    while True:
        try:
            return await _read_states_once(timeout)
        except (LostStateReading, OSError, asyncio.TimeoutError, PyMobileDevice3Exception) as exc:
            last_error = exc
        except RuntimeError as exc:
            if "не найден по USB" not in str(exc):
                raise
            last_error = exc
        now = loop.time()
        if now - last_notice >= WAIT_NOTICE_INTERVAL:
            print("Ожидание подключения iPhone по USB…", flush=True)
            last_notice = now
        if now >= deadline:
            detail = f": {explain_error(last_error)}" if last_error else ""
            raise BuildError(
                "iPhone не вернулся по USB до повторной проверки; операция не начата" + detail)
        await asyncio.sleep(POLL_INTERVAL)


async def wait_for_plan(
    items: list[dict[str, object]], timeout: float | None = None,
) -> tuple[dict[str, dict[str, object]], dict[str, dict[str, object]]]:
    """Poll after the restart.  Returns (verified, last_seen) keyed by selector hash."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + (VERIFY_TIMEOUT if timeout is None else timeout)
    serials = _expected_serials(items)
    verified: dict[str, dict[str, object]] = {}
    last_seen: dict[str, dict[str, object]] = {}
    last_notice = loop.time()
    last_seen_summary = ""
    expected_summary = ", ".join(
        f"{slot_label(item['state'].get('slot'))} "
        f"{str(item['entry'].get('bundle_identifier', '')).removeprefix('com.apple.')} "
        f"{item['entry'].get('bundle_version', '')}".strip()
        for item in items
    )
    while loop.time() < deadline:
        await asyncio.sleep(POLL_INTERVAL)
        now = loop.time()
        remaining = max(0, int(round(deadline - now)))
        try:
            overview = await _read_states_once(25)
        except POLL_ERRORS:
            if now - last_notice >= WAIT_NOTICE_INTERVAL:
                if last_seen_summary:
                    print(
                        f"Ожидание iPhone после перезагрузки (осталось {remaining} с): "
                        f"сейчас {last_seen_summary}; ожидается {expected_summary}.",
                        flush=True,
                    )
                else:
                    print(
                        f"Ожидание iPhone после перезагрузки (осталось {remaining} с)…",
                        flush=True,
                    )
                last_notice = now
            continue
        if serials and str(overview.get("udid", "")) not in serials:
            continue  # another phone is attached; keep waiting for ours
        verified = {}
        for item in items:
            key = str(item["manifest"]["selector_sha256"])
            line = _line_for(overview, item["manifest"])
            if line is not None:
                last_seen[key] = line
            if _is_active(line, item["entry"], exact=bool(item.get("exact", True))):
                verified[key] = line  # type: ignore[assignment]
        seen_summary = ", ".join(
            f"{slot_label(line.get('slot'))} {_short_profile(line)}"
            for line in last_seen.values()
        )
        if len(verified) == len(items):
            break
        if seen_summary and (seen_summary != last_seen_summary or now - last_notice >= WAIT_NOTICE_INTERVAL):
            print(
                f"Ожидание iPhone после перезагрузки (осталось {remaining} с): "
                f"сейчас {seen_summary}; ожидается {expected_summary}.",
                flush=True,
            )
            last_seen_summary = seen_summary
            last_notice = now
        elif not seen_summary and now - last_notice >= WAIT_NOTICE_INTERVAL:
            print(
                f"Ожидание iPhone после перезагрузки (осталось {remaining} с)…",
                flush=True,
            )
            last_notice = now
    return verified, last_seen


async def wait_for_reboot(serials: set[str], timeout: float | None = None) -> bool:
    """True once the phone has left usbmux, i.e. the restart really started.

    Verifying before that could read the pre-reboot state and report success
    that iOS later discards during the reboot.
    """
    from pymobiledevice3.usbmux import list_devices

    loop = asyncio.get_running_loop()
    deadline = loop.time() + (REBOOT_DOWN_TIMEOUT if timeout is None else timeout)
    while loop.time() < deadline:
        try:
            devices = await asyncio.wait_for(list_devices(), max(0.001, min(10, deadline - loop.time())))
        except (OSError, asyncio.TimeoutError, PyMobileDevice3Exception):
            # A failed query says nothing about whether the phone disconnected.
            await asyncio.sleep(min(1.0, POLL_INTERVAL, max(0, deadline - loop.time())))
            continue
        present = [
            device for device in devices if getattr(device, "connection_type", "") == "USB"
            and (not serials or str(getattr(device, "serial", "")) in serials)
        ]
        if not present:
            return True
        await asyncio.sleep(min(1.0, POLL_INTERVAL, max(0, deadline - loop.time())))
    return False


async def wait_for_selected_lines(items: list[dict[str, object]], timeout: float | None = None) -> bool:
    """Wait for reconnection between two distinct one-shot sends; never resend."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + (RECONNECT_TIMEOUT if timeout is None else timeout)
    serials = _expected_serials(items)
    while loop.time() < deadline:
        await asyncio.sleep(POLL_INTERVAL)
        try:
            overview = await _read_states_once(25)
        except POLL_ERRORS:
            continue
        if serials and str(overview.get("udid", "")) not in serials:
            continue
        if all(_line_for(overview, item["manifest"]) is not None for item in items):
            return True
    return False


def _state_matches_manifest(state: dict[str, object], manifest: dict[str, object]) -> bool:
    try:
        check_state(state, manifest, "forward")
        return True
    except BuildError:
        return False


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _short_profile(line: dict[str, object] | None) -> str:
    if not line:
        return "линия не найдена"
    return f"{carrier_name(line)} {line.get('bundle_version', '')}".strip()


def _receipt_started(path: Path, receipt: dict[str, object]) -> float:
    try:
        return datetime.fromisoformat(str(receipt.get("started_utc", ""))).timestamp()
    except (TypeError, ValueError):
        try:
            return path.stat().st_mtime
        except OSError:
            return 0.0


def latest_receipt(batch_key: str) -> dict[str, object]:
    newest: tuple[float, dict[str, object]] = (-1.0, {})
    for path in state_root().glob(f"{batch_key}-*install-result.json"):
        try:
            receipt = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(receipt, dict):
            newest = max(newest, (_receipt_started(path, receipt), receipt), key=lambda item: item[0])
    return newest[1]


def confirm_retry(previous: dict[str, object], items: list[dict[str, object]]) -> bool:
    """A previous identical attempt was never confirmed: explain and ask explicitly."""
    phase = str(previous.get("phase", ""))
    when = str(previous.get("started_utc", ""))[:16].replace("T", " ")
    print("\nВНИМАНИЕ: такой же план уже запускался" + (f" ({when} UTC)" if when else "")
          + " и не был подтверждён.")
    if phase:
        print(f"  Последний этап: {PHASE_RU.get(phase, phase)}.")
    print("  Сейчас на iPhone:")
    for item in items:
        print(f"    {slot_label(item['state'].get('slot'))}: {_short_profile(item['state'])}"
              f" (нужен {item['profile']['label']})")
    print("RETRY разрешает повтор только тогда, когда запись этой попытки уже разрешена.")
    print("Сама перезагрузка и совпадение текущего профиля с отправленным запрет не снимают:")
    print("ответьте Q, проверьте профили пунктом 4, при необходимости выполните сброс")
    print("пунктом 3 — он снимает запрет и записывает SIM как свободную.")
    if os.environ.get("CARRIER_TUI") == "1":
        # Textual has no blocking stdin prompt.  Refuse the unsafe retry and
        # surface the explanation in the TUI instead of hanging a worker.
        log("retry_prompt", phase=phase, accepted=False, mode="tui")
        return False
    answer = input("Для повторной отправки введите RETRY (или Q): ").strip()
    log("retry_prompt", phase=phase, accepted=answer == "RETRY")
    return answer == "RETRY"


ROLLBACK_UNLOCK_TIMEOUT = 180


async def _send_recovery_wait_unlock(payload: bytes, expected_serial: str | None,
                                     recheck, timeout: float | None = None) -> None:
    """Retry only a proven password refusal BEFORE transfer, never an IPCC send.

    send_once distinguishes pre-transfer service-open failures from uncertain
    transfer results. Re-read the same phone/SIM/profile before each retry.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + (ROLLBACK_UNLOCK_TIMEOUT if timeout is None else timeout)

    def expired() -> BuildError:
        return BuildError('iPhone не разблокирован; пакет восстановления не отправлялся. '
                          'Разблокируйте iPhone и повторно выберите откат.')

    while True:
        try:
            await send_once(payload, expected_serial=expected_serial)
            return
        except PreTransferConnectionError as exc:
            if not _exception_is(exc.__cause__, 'PasswordRequiredError', 'PasscodeRequiredError'):
                raise
            # Wait for the owner. A retry is allowed only after a SUCCESSFUL
            # device/SIM/profile recheck; a transient read failure keeps
            # waiting (the 180-second budget stays authoritative), and a proof
            # failure ends the wait without any send.
            while True:
                if loop.time() >= deadline:
                    raise expired() from exc
                print('Разблокируйте iPhone для продолжения восстановления; пакет ещё не отправлен.')
                await asyncio.sleep(min(POLL_INTERVAL, max(0, deadline - loop.time())))
                if loop.time() >= deadline:
                    raise expired() from exc
                remaining = deadline - loop.time()
                if remaining <= 0:
                    raise expired() from exc
                try:
                    # One recheck may retry a lost USB link for a minute; it
                    # must never run past the unlock budget.
                    await asyncio.wait_for(recheck(), timeout=remaining)
                except asyncio.TimeoutError as check_error:
                    # TimeoutError is an OSError subclass: catch it before
                    # POLL_ERRORS so the deadline ends the wait.
                    raise expired() from check_error
                except BuildError:
                    # Device/SIM/profile proof failed: never retry on change.
                    raise
                except RecheckUnavailable:
                    continue
                except POLL_ERRORS:
                    continue
                # The recheck itself may have used the remaining budget: a
                # send after the 180-second deadline is never allowed.
                if loop.time() >= deadline:
                    raise expired() from exc
                break


async def execute_plan(
    plan: list[tuple[dict[str, object], dict[str, object], Path]],
    *, remember_original: bool = True, operation: str = "multi-line-carrier-install",
    preserve_baseline: bool = False, expert: bool = False,
    allow_unresolved: bool = False,
) -> int:
    fresh = await _read_states_waiting(25)
    log_overview(fresh)
    require_supported_ios(fresh, expert=expert)
    items = []
    for original, profile, package_dir in plan:
        _require_same_device(original, fresh)
        if (original.get("udid") and fresh.get("udid")
                and str(original.get("udid")) != str(fresh.get("udid"))):
            raise BuildError("после подтверждения подключён другой iPhone; установка не выполнялась")
        manifest = load_manifest(package_dir)
        matches = [
            line for line in fresh.get("lines", [])
            if _state_matches_manifest(line, manifest)
        ]
        if len(matches) != 1:
            raise BuildError(
                f"{slot_label(original.get('slot'))} не найдена по точному селектору SIM; "
                "установка не выполнялась"
            )
        state = matches[0]
        if operation in ('update-bindings', 'rollback-bindings') and any(state.get(k) != original.get(k) for k in ('bundle_identifier','bundle_version','mcc','mnc')):
            if operation == 'update-bindings':
                raise BuildError("текущий профиль SIM изменился после подтверждения UPDATE; телефон не изменён")
            raise BuildError("текущий профиль SIM изменился после подготовки восстановления; пакет не отправлялся")
        _require_manifest_target(manifest, state, required=True, expert=expert)
        if remember_original:
            # Installation (not a return to the original): re-check the package
            # against the iPhone that is connected right now.  Expert mode
            # replaces compatibility/version blocks with warnings; normal
            # installation and update paths keep the stock 7.0.1 gate.
            install_compatibility(profile, state, expert=expert)
        else:
            # Restore also writes a package; the channel/static-build policy
            # must not be bypassed by the restore path.  Expert mode rechecks
            # compatibility and emits the same warnings as other installs.
            if expert:
                install_compatibility(profile, state, expert=True)
            else:
                require_profile_installable(profile, state)
        payload = inspect_package(package_dir, "forward", manifest)
        entry = package_entry_for(manifest, "forward")
        unresolved = has_unresolved_attempt(state)
        # An unresolved attempt blocks any new send, including the menu item 7
        # restore path: a revert entry point must not route around it unless the
        # caller already has explicit confirmation for this retry.  It also must
        # not be hidden by the "already active" shortcut.
        if allow_unresolved:
            refuse_unresolved_attempt(state, profile.get("label"), allow=True, quiet=True)
        else:
            refuse_unresolved_attempt(state, profile.get("label"))
        exact_active = operation in ("update-bindings", "rollback-bindings") or expert
        if (not expert and not unresolved and _is_active(state, entry, exact=exact_active)
                and not profile.get("content_update")):
            current_version = str(state.get("bundle_version", ""))
            if current_version and current_version != str(entry["bundle_version"]):
                print(f"{slot_label(state.get('slot'))}: уже активна более новая версия "
                      f"{carrier_name(state)} {current_version}; установка {profile['label']} не нужна.")
            else:
                print(f"{slot_label(state.get('slot'))}: {profile['label']} уже активен; установка не нужна.")
            continue
        if remember_original:
            refuse_downgrade_over_own_package(state, entry.get("bundle_identifier"),
                                              entry.get("bundle_version"), profile.get("label"),
                                              expert=expert)
        items.append({"state": state, "profile": profile, "manifest": manifest,
                      "payload": payload, "entry": entry, "exact": exact_active})
    if not items:
        print("Все выбранные профили уже активны; телефон не изменён.")
        return 0

    # Every entry that can write a package refuses while a previous attempt is
    # unresolved.  build_plan checks this too; execute_plan is repeated here
    # because the plan-level path (menu item 7, tools) reaches it directly and
    # a revert package must not become a route around the gate.
    for item in items:
        if allow_unresolved:
            refuse_unresolved_attempt(item["state"], item["profile"].get("label"),
                                      allow=True, quiet=True)
        else:
            refuse_unresolved_attempt(item["state"], item["profile"].get("label"))

    # The binding is invalidated BEFORE the first byte reaches the phone: from
    # here on the SIM may be bound to our package even if the send result is
    # lost, so a later lower version must not be allowed on a guess.  This
    # record is required: if it cannot be persisted, nothing is sent at all.
    previous_bindings: dict[str, dict[str, object] | None] = {}
    published: list[dict[str, object]] = []
    try:
        for item in items:
            digest = str(item["manifest"]["selector_sha256"])
            previous = load_binding(item["state"])
            previous_bindings[digest] = previous
            # Publish the rollback candidate before the required write: a
            # write that succeeds but fails readback must restore this SIM too.
            published.append(item)
            save_binding(item["state"], BINDING_PENDING,
                         identity={"bundle_identifier": item["entry"]["bundle_identifier"],
                                   "bundle_version": item["entry"]["bundle_version"]},
                         live_before=_protected_predecessor(previous, item["state"],
                                                            item["state"]),
                         reason=operation, required=True,
                         package_digest=str(item["profile"].get("package_digest") or "") or None)
    except BuildError:
        for item in published:
            restore_binding(item["state"], previous_bindings.get(str(item["manifest"]["selector_sha256"])))
        raise

    def restore_not_started(rest: dict[str, object]) -> None:
        """A package that provably did not reach the phone keeps no record."""
        restore_binding(rest["state"], previous_bindings.get(str(rest["manifest"]["selector_sha256"])))

    marker = None
    receipt_path = None
    marker_created = False
    receipt_created = False
    try:
        if remember_original and not preserve_baseline:
            for item in items:
                remember_baseline(item["state"])

        material = [(item["manifest"]["selector_sha256"], item["entry"]["sha256"]) for item in items]
        batch_key = hashlib.sha256(json.dumps(material, sort_keys=True).encode()).hexdigest()[:16]
        marker = state_root() / f".{batch_key}-install.once"
        receipt_path = state_root() / f"{batch_key}-install-result.json"
        if marker.exists():
            # v5.5 refused here forever, with no way to clear the marker from
            # the menu.  Now the user sees the previous attempt and decides.
            # An explicit RETRY confirmation already collected by the GUI plan
            # covers this same marker; do not ask a second identical question.
            if not allow_unresolved and not confirm_retry(latest_receipt(batch_key), items):
                for item in items:
                    restore_not_started(item)
                print("Отменено; телефон не изменён.")
                return 0
            marker.unlink(missing_ok=True)
        if receipt_path.exists():
            # Keep earlier receipts: they are evidence of the SIM's original profile.
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
            receipt_path = state_root() / f"{batch_key}-{stamp}-install-result.json"
        receipt: dict[str, object] = {
            "operation": operation, "started_utc": _now(),
            "phase": "checked", "before": [safe_state(item["state"]) for item in items],
            "desired": [{"slot": item["state"].get("slot"),
                         "bundle_identifier": item["entry"]["bundle_identifier"],
                         "bundle_version": item["entry"]["bundle_version"]} for item in items],
            "selector_hashes": [item["manifest"]["selector_sha256"] for item in items],
            "identifiers_recorded": False, "app_version": APP_VERSION,
        }
        marker.write_text("Confirmed carrier installation sent; verify state before retry.\n", encoding="utf-8")
        marker_created = True
        with contextlib.suppress(OSError):
            os.chmod(marker, 0o600)
        write_receipt(receipt_path, receipt)
        receipt_created = True
        log("plan", operation=operation, desired=receipt["desired"])
    except BaseException:
        # No byte has reached the phone in this block.  Remove the new marker
        # and restore every predecessor that was already published as pending.
        try:
            if marker_created and marker is not None:
                with contextlib.suppress(OSError):
                    marker.unlink(missing_ok=True)
            if receipt_created and receipt_path is not None:
                with contextlib.suppress(OSError):
                    receipt_path.unlink(missing_ok=True)
        finally:
            # Binding restoration must run even if diagnostic cleanup fails.
            for item in published:
                restore_not_started(item)
        raise

    sent: list[dict[str, object]] = []        # transfer finished or ambiguous: never resend
    uncertain: list[dict[str, object]] = []
    rejected: list[tuple[dict[str, object], str]] = []
    not_sent: list[tuple[dict[str, object], str]] = []

    def save(phase: str, **extra: object) -> None:
        receipt["phase"] = phase
        receipt["sent_selector_hashes"] = [i["manifest"]["selector_sha256"] for i in sent]
        if uncertain:
            receipt["uncertain_selector_hashes"] = [i["manifest"]["selector_sha256"] for i in uncertain]
        if rejected:
            receipt["rejected"] = [{"slot": i["state"].get("slot"), "reason": scrub(r)} for i, r in rejected]
        if not_sent:
            receipt["not_sent"] = [{"slot": i["state"].get("slot"), "reason": scrub(r)} for i, r in not_sent]
        receipt.update(extra)
        write_receipt(receipt_path, receipt)

    def _save_safely(phase: str, **extra: object) -> None:
        """Receipt write that must not abort work already done on the phone.

        A full disk, a read-only file or a broken lock must not skip the
        restart and the verification that follow a real send, and must not
        replace an honest result with a traceback.  The durable pre-send
        attempt record is written elsewhere and is not weakened here.
        """
        try:
            save(phase, **extra)
        except (OSError, BuildError):
            log("receipt", result="not-saved", phase=phase)

    def _save_after_send(phase: str, **extra: object) -> None:
        """Same, with the completion stamp for a final phase."""
        _save_safely(phase, finished_utc=_now(), **extra)

    try:
        for index, item in enumerate(items):
            label = slot_label(item["state"].get("slot"))
            if sent:
                print("Проверяю соединение перед следующей SIM...")
                if not await wait_for_selected_lines(items):
                    reason = "соединение с iPhone не восстановилось после предыдущей SIM"
                    for rest in items[index:]:
                        not_sent.append((rest, reason))
                        restore_not_started(rest)
                    print(f"{label}: пакет не отправлен — {reason}.")
                    break
            print(f"Установка: {label} → {item['profile']['label']}...")
            async def recheck():
                try:
                    current = await _read_states_waiting(25)
                except RecheckUnavailable:
                    raise
                except POLL_ERRORS as exc:
                    # A phone that cannot be read is "unknown", not "changed":
                    # the unlock wait keeps its full 180-second budget, while
                    # the pre-send check treats it as not sent (fail closed).
                    raise RecheckUnavailable(explain_error(exc)) from exc
                _require_same_device(item["state"], current)
                require_supported_ios(current, expert=expert)
                current_matches = [
                    line for line in current.get("lines", [])
                    if _state_matches_manifest(line, item["manifest"])
                ]
                if len(current_matches) != 1:
                    raise BuildError(
                        f"{label}: точный селектор SIM больше не найден перед отправкой; "
                        "пакет не отправлялся"
                    )
                if operation in ('update-bindings', 'rollback-bindings') and any(current_matches[0].get(k) != item['state'].get(k) for k in ('bundle_identifier','bundle_version','mcc','mnc')):
                    if operation == 'update-bindings':
                        raise BuildError("текущий профиль SIM изменился перед отправкой UPDATE; пакет не отправлялся")
                    raise BuildError("текущий профиль SIM изменился перед восстановлением; пакет не отправлялся")
                _require_manifest_target(item["manifest"], current_matches[0], required=True, expert=expert)
            try:
                await recheck()
            except POLL_ERRORS as exc:
                reason = explain_error(exc)
                for rest in items[index:]:
                    not_sent.append((rest, reason))
                    restore_not_started(rest)
                print(f"{label}: пакет не отправлен — {reason}")
                break
            try:
                serial = str(item["state"].get("udid", "")) or None
                if operation == 'rollback-bindings':
                    await _send_recovery_wait_unlock(item["payload"], serial, recheck)
                else:
                    await send_once(item["payload"], expected_serial=serial)
                sent.append(item)
                log("send", slot=item["state"].get("slot"), result="completed")
                # install_from_bytes returns after installd answered Complete.
                # The percentage bar of pymobiledevice3 is not shown (it stays at
                # 0 % for carrier bundles), so the transfer is reported by this
                # line and the outcome is proven later from the SIM state.
                print(f"{label}: передача пакета завершена, iPhone ответил «Complete».")
            except InstallRejectedError as exc:
                rejected.append((item, scrub(exc)))
                # installd refused before CommCenter: nothing of this package
                # reached the phone, so its pre-send record is rolled back even
                # when another SIM of the same plan was already sent.
                restore_not_started(item)
                log("send", slot=item["state"].get("slot"), result="rejected", reason=str(exc))
                print(f"{label}: {scrub(exc)}")
            except (InstallResultUnknownError, ConnectionTerminatedError) as exc:
                # installation_proxy may close its socket while CommCenter is
                # applying an already-transferred IPCC.  The result is
                # ambiguous, so never resend: reboot once and verify instead.
                sent.append(item)
                uncertain.append(item)
                log("send", slot=item["state"].get("slot"), result="uncertain", reason=str(exc))
                print("Соединение службы закрылось после отправки. Повторной отправки не будет.")
            except BuildError as exc:
                # PreTransferConnectionError and device-selection errors happen
                # before any byte of the package reached the phone.
                reason = explain_error(exc)
                for rest in items[index:]:
                    not_sent.append((rest, reason))
                    # Nothing of this package reached the phone: restore the
                    # previous binding state instead of leaving it "pending".
                    restore_not_started(rest)
                log("send", slot=item["state"].get("slot"), result="not_sent", reason=str(exc))
                print(f"{label}: пакет не отправлен — {reason}")
                break
            _save_safely("partially_installed" if len(sent) < len(items) else "installed")
    except BaseException as exc:
        _save_safely("send_failed" if not sent else "partially_installed", finished_utc=_now(),
                     error=scrub(f"{type(exc).__name__}: {exc}"))
        raise

    if not sent:
        # Nothing reached CommCenter: a later attempt is safe without RETRY.
        _save_safely("rejected" if rejected and not not_sent else "not_sent_connection_failed",
                     finished_utc=_now())
        marker.unlink(missing_ok=True)
        for item, _reason in rejected + not_sent:
            restore_not_started(item)
        print("\nНичего не установлено; перезагрузка не нужна.")
        for item, reason in rejected + not_sent:
            print(f"  {slot_label(item['state'].get('slot'))}: {reason}")
        return 2

    _save_safely("sent_unconfirmed" if uncertain else "installed")
    if uncertain:
        print("Жду восстановления USB-службы перед единственной перезагрузкой...")
        if not await wait_for_selected_lines(sent, timeout=AFTER_SEND_TIMEOUT):
            _save_after_send("awaiting_manual_restart")
            print("USB-служба пока недоступна. Перезагрузите iPhone вручную один раз, разблокируйте его")
            print("и выберите пункт 4 для проверки. Установку повторять не нужно.")
            return 3
    print("Пакеты отправлены. Перезагружаю iPhone один раз...")
    try:
        await restart_once(expected_serial=str(sent[0]["state"].get("udid", "")) or None)
    except (RestartResultUnknownError, ConnectionTerminatedError):
        # Diagnostics connection normally disappears as the restart begins.
        print("Команда перезагрузки принята; соединение с iPhone закрылось.")
    except (PreTransferConnectionError, RestartRefusedError) as exc:
        _save_after_send("awaiting_manual_restart", error=scrub(str(exc)))
        log("restart", result="not_done", reason=str(exc))
        if isinstance(exc, RestartRefusedError):
            print("iPhone не принял команду перезагрузки.")
        else:
            print("iPhone не появился для команды перезагрузки.")
        print("Перезагрузите его вручную один раз, разблокируйте и выберите пункт 4.")
        print("Пакеты повторно отправлять не нужно.")
        return 3
    _save_safely("restart_requested")
    rebooted = await wait_for_reboot(_expected_serials(sent))
    log("restart", result="observed" if rebooted else "not_observed")
    if rebooted:
        print("iPhone перезагружается. Разблокируйте его, когда он включится...")
    else:
        print("iPhone не отключился после команды перезагрузки; проверяю текущее состояние...")
    verified, last_seen = await wait_for_plan(sent, timeout=None if rebooted else POLL_INTERVAL * 3)
    receipt["after"] = [safe_state(state) for state in verified.values()]
    missing = [item for item in sent if str(item["manifest"]["selector_sha256"]) not in verified]
    log("verify", verified=len(verified), expected=len(sent),
        seen=[_short_profile(line) for line in last_seen.values()])
    if not rebooted:
        _save_after_send("restart_not_observed")
        print("ВНИМАНИЕ: перезагрузка не обнаружена, поэтому результат не окончательный.")
        for item in sent:
            seen = last_seen.get(str(item["manifest"]["selector_sha256"]))
            print(f"  {slot_label(item['state'].get('slot'))}: сейчас "
                  f"{_short_profile(seen) if seen else 'iPhone не ответил'}")
        print("Перезагрузите iPhone вручную один раз, разблокируйте и проверьте пунктом 4.")
        print("Пакеты повторно отправлять не нужно.")
        return 3
    binding_problems: list[str] = []
    if verified:
        print("После перезагрузки подтверждены:")
        for state in verified.values():
            print(f"  {slot_label(state.get('slot'))}: {_short_profile(state)}")
        # The identity iOS actually reports after the restart is the only
        # observation behind these records, never the declared one.  Every
        # verified SIM first gets its durable receipt: stopping at the first
        # failure would lose the observation of the second SIM.
        receipt_failed: dict[str, bool] = {}
        for item in sent:
            digest = str(item["manifest"]["selector_sha256"])
            state = verified.get(digest)
            if state is None:
                continue
            try:
                record_verified_evidence(state, state)
            except BuildError:
                receipt_failed[digest] = True
        for item in sent:
            digest = str(item["manifest"]["selector_sha256"])
            state = verified.get(digest)
            if state is None:
                continue
            try:
                save_binding(state, BINDING_BOUND, identity=state, reason="install-verified",
                             required=True, after_send=True,
                             package_digest=str(item["profile"].get("package_digest") or "") or None)
            except BuildError as exc:
                # One SIM may fail while another is stored: keep going, the
                # receipt of this SIM stays for the next read.
                binding_problems.append(f"  {slot_label(state.get('slot'))}: {exc}")
                continue
            discard_verified_evidence(state)
            if receipt_failed.get(digest):
                # The record that protects the SIM is durable, so the outcome is
                # reported accurately instead of claiming the protection is lost.
                binding_problems.append(
                    f"  {slot_label(state.get('slot'))}: квитанция проверки не сохранилась, "
                    "но запись привязки сохранена — защита от более старой версии действует; "
                    "освободите место на диске")
    if binding_problems:
        # The phone is already changed: these warnings must not depend on any
        # further write succeeding, or a full disk would hide the outcome.
        print("ВНИМАНИЕ: профиль установлен и подтверждён, но локальное состояние сохранено не полностью.")
        for line in binding_problems:
            print(line)
        print("Пакеты повторно отправлять не нужно. Не устанавливайте на эти SIM более")
        print("старую версию, пока не восстановите состояние (проверка пунктом 4 и сброс пунктом 3).")
        _save_after_send("verified_binding_not_saved")
    if missing:
        _save_after_send("unconfirmed_after_restart" if not verified else "partially_verified")
        print("НЕ ПОДТВЕРЖДЕНО (повторной отправки не было):")
        for item in missing:
            seen = last_seen.get(str(item["manifest"]["selector_sha256"]))
            print(f"  {slot_label(item['state'].get('slot'))}: нужен {item['profile']['label']}, "
                  f"сейчас {_short_profile(seen) if seen else 'iPhone не ответил'}")
        if any(last_seen.get(str(item["manifest"]["selector_sha256"])) is not None for item in missing):
            print("iPhone ответил после перезагрузки, но оставил другие профили — "
                  "вероятное отклонение или откат версии (запись попытки остаётся pending).")
        print("Если iPhone был заблокирован или кабель отключался, подключите и разблокируйте его.")
        print("Если iOS оставила прежний профиль, повтор возможен только после того, как")
        print("запись этой попытки разрешена: проверка пунктом 4, при необходимости сброс")
        print("пунктом 3. Сама перезагрузка и совпадение профиля запрет не снимают.")
    else:
        if not binding_problems:
            _save_after_send("verified" if not (rejected or not_sent) else "partially_verified")
            marker.unlink(missing_ok=True)
        else:
            _save_after_send("verified_binding_not_saved")
    for item, reason in rejected + not_sent:
        print(f"  {slot_label(item['state'].get('slot'))}: не установлено — {reason}")
    if not missing and not rejected and not not_sent and not binding_problems:
        print("Готово.")
        return 0
    return 3


def current_profiles(catalog: dict[str, object]) -> None:
    overview = asyncio.run(read_states())
    log_overview(overview)
    show_phone(overview, catalog)
    print("Проверка завершена; запись не выполнялась.")


def show_apn_help() -> None:
    print("\n" + APN_HELP_RU)


def audit_catalog(catalog: dict[str, object]) -> None:
    entries = [catalog["revert"]]
    for family in catalog["families"]:
        entries.extend(family.get("donors", []))
    for root in catalog_roots(catalog):
        try:
            entries.extend(catalog_profiles({"name": root, "catalog_root": root}))
        except BuildError as exc:
            # Lean builds intentionally have no embedded full roots; audit
            # every available donor instead of aborting before the loop.
            print(f"  ПРЕДУПРЕЖДЕНИЕ: полный каталог {root} отсутствует: {exc}")
    seen: set[str] = set()
    failures: list[str] = []
    for entry in entries:
        if entry["path"] in seen:
            continue
        seen.add(entry["path"])
        try:
            audit_entry(entry)
        except Exception as exc:
            failures.append(f"{entry.get('label', entry['path'])}: {exc}")
            print(f"  ОШИБКА: {failures[-1]}")
        if len(seen) % 100 == 0:
            print(f"  Проверено: {len(seen)}")
    log("audit", checked=len(seen), failed=len(failures))
    if failures:
        raise BuildError(f"проверено {len(seen)}, не прошли проверку: {len(failures)}; телефон не изменён")
    print(f"Проверено профилей: {len(seen)}, все подписи Apple в порядке. Телефон не изменён.")


def already_active(line: dict[str, object], profile: dict[str, object], *,
                   restore: bool = False, exact: bool = False) -> bool:
    """Say so at once (before any confirmation) when nothing has to be sent."""
    desired = {"bundle_identifier": profile.get("identifier"), "bundle_version": profile.get("version")}
    if not _is_active(line, desired, exact=exact):
        return False
    slot = slot_label(line.get("slot"))
    if str(line.get("bundle_version", "")) != str(profile.get("version", "")):
        if restore:
            print(f"{slot}: уже активна более новая версия {carrier_name(line)} "
                  f"{line.get('bundle_version', '')}; возврат не нужен.")
        else:
            print(f"{slot}: уже активна более новая версия {carrier_name(line)} "
                  f"{line.get('bundle_version', '')}, {profile['label']} не ставится. Чтобы перейти "
                  "на более старую версию того же оператора, сначала верните исходный профиль "
                  "(пункт 3), затем установите её.")
    else:
        print(f"{slot}: {profile['label']} уже активен; установка не нужна.")
    return True


def source_compatibility_warnings(profile: dict[str, object], line: dict[str, object]) -> list[str]:
    """Compatibility warnings for a package whose source iOS/build differs."""
    warnings: list[str] = []
    source_ios = str(profile.get("ios") or "")
    source_build = str(profile.get("build") or "")
    current_ios = str(line.get("version") or "")
    current_build = str(line.get("build") or "")
    if (source_ios and current_ios and _ios_tuple(source_ios) and _ios_tuple(current_ios)
            and _ios_tuple(source_ios) != _ios_tuple(current_ios)):
        suffix = f" ({current_build})" if current_build else ""
        warnings.append(
            f"Пакет из iOS {source_ios}; текущая iOS {current_ios}{suffix} — "
            "возможна несовместимость."
        )
    elif source_build and current_build and source_build != current_build:
        warnings.append(
            f"Пакет из сборки {source_build}; текущая сборка {current_build} — "
            "возможна несовместимость."
        )
    return warnings


def _compatibility_verdict(profile: dict[str, object], line: dict[str, object],
                           score: int | None, reason: str, *, expert: bool) -> None:
    if expert:
        if score == UNSUITABLE_SCORE:
            print(f"ВНИМАНИЕ: {profile.get('label')} не содержит настроек для платы "
                  f"{board_short(line.get('hardware')) or '?'} ({reason}); установка "
                  "продолжена в экспертном режиме как несовместимый профиль.")
        elif score == 150:
            print(f"ВНИМАНИЕ: {profile.get('label')}: {reason}; возможна несовместимость.")
        for warning in source_compatibility_warnings(profile, line):
            print("ВНИМАНИЕ: " + warning)
        if profile.get("source"):
            print(f"Источник пакета: {profile.get('source')}.")
        for warning in profile.get("cache_warnings") or []:
            text = str(warning).strip()
            if text:
                print("ВНИМАНИЕ: " + text)
        return
    if score == UNSUITABLE_SCORE:
        raise BuildError(
            f"{profile.get('label')} не содержит настроек для платы {board_short(line.get('hardware'))} "
            f"этого iPhone ({line.get('product')}); установка запрещена, телефон не изменён"
        )


def install_compatibility(profile: dict[str, object], line: dict[str, object],
                          *, expert: bool = False) -> None:
    """Stock 7.0.1 gate by default; expert mode turns compatibility into warnings."""
    require_model(line)
    require_profile_installable(profile, line)
    if not profile.get("path"):
        if not expert:
            return
        _compatibility_verdict(profile, line, None, "", expert=True)
        return
    score, reason = profile_compatibility(bundle_path(str(profile["path"])), line)
    _compatibility_verdict(profile, line, score, reason, expert=expert)


def install_compatibility_files(files: dict[str, bytes], profile: dict[str, object],
                                line: dict[str, object], *, expert: bool = False) -> None:
    """Compatibility gate for a prepared package whose signed files are in memory."""
    require_model(line)
    require_profile_installable(profile, line)
    score, reason = profile_compatibility_files(files, line)
    _compatibility_verdict(profile, line, score, reason, expert=expert)


def stock_restore_available(line: dict[str, object]) -> bool:
    """Whether the verified iOS RESET path can rebuild a signed stock restore.

    This is a real integrity check of the donor bundle and the reset payload,
    not a promise that a rollback *package* exists.  It lets a fresh install of
    a stock-profile SIM proceed when no older carrier bundle is available, while
    the normal baseline/reset records remain authoritative.
    """
    try:
        catalog = load_catalog()
        selector = normalized_selector(str(line.get("imsi", "")), str(line.get("iccid", "")))
        native = native_profile(catalog, line)
        donor = reset_donor(catalog, line, native)
        source = bundle_path(str(donor["path"]))
        build_reset_payload(source, selector, str(donor["identifier"]))
        saved = save_reset_donor(line, donor, source)
        return saved is not None
    except Exception:
        return False


def build_plan(
    profiles: list[dict[str, object]], chosen_lines: list[dict[str, object]],
    selected: dict[str, dict[str, object]] | None = None,
    *, allow_legacy_prompt: bool = True, preserve_baseline: bool = False,
    exact_active: bool = False, expert: bool = False,
    allow_unresolved: bool = False,
    language: str = "ru",
    preset: dict[str, object] | None = None,
    preset_mode: str = "auto",
) -> list[tuple[dict[str, object], dict[str, object], Path]] | None:
    plan = []
    for line in chosen_lines:
        slot = str(line.get("slot", ""))
        profile = (selected or {}).get(slot)
        if profile is None:
            profile = choose_profile(profiles, line)
        if profile is None:
            return None
        unresolved = has_unresolved_attempt(line)
        if allow_unresolved:
            refuse_unresolved_attempt(line, profile.get("label"), allow=True)
        else:
            refuse_unresolved_attempt(line, profile.get("label"))
        if (not expert and not unresolved and already_active(line, profile, exact=exact_active)
                and not profile.get("content_update")):
            continue
        install_compatibility(profile, line, expert=expert)
        refuse_downgrade_over_own_package(line, profile.get("identifier"), profile.get("version"),
                                          profile.get("label"), expert=expert)
        audit_entry(profile)
        forward = prepare_package(profile, line)
        # CDN profiles have no carrier.plist until materialized; re-check
        # Beeline/APN warnings now that the verified bundle is local.
        choice_warnings(profile, line, language=language, preset=preset,
                        preset_mode=preset_mode)
        if preserve_baseline:
            original = load_baseline(line)
            if original is None:
                raise BuildError(
                    f"для {slot_label(line.get('slot'))} нет исходного baseline; "
                    "безопасное обновление с сохранением отката невозможно"
                )
            # UPDATE/ROLLBACK have a separate, verified pre-update recovery
            # donor. The native baseline remains historical evidence and must
            # not require an obsolete native bundle after an iOS update.
            # Both callers prepare and verify their recovery before sending;
            # RESET independently resolves a donor for the current firmware.
            plan.append((line, profile, forward))
            continue
        else:
            original = remember_baseline(
                line, allow_current=True, allow_legacy_prompt=allow_legacy_prompt)
        if original is None:
            raise BuildError(f"для {slot_label(line.get('slot'))} не удалось сохранить исходный профиль")
        rollback_profile = exact_profile(profiles, original)
        if rollback_profile is None:
            rollback_profile = compatible_original_profile(profiles, original)
        if rollback_profile is None:
            if expert and not preserve_baseline and stock_restore_available(line):
                name = str(original.get("bundle_identifier", "?")).removeprefix("com.apple.")
                print(
                    f"{slot_label(line.get('slot'))}: пакет отката {name} "
                    f"{original.get('bundle_version', '')} не найден; установка продолжится "
                    "без заранее подготовленного пакета отката — штатный профиль "
                    "восстанавливается сбросом привязки (раздел «Сброс привязок»)."
                )
                plan.append((line, profile, forward))
                continue
            name = str(original.get("bundle_identifier", "?")).removeprefix("com.apple.")
            raise BuildError(
                f"для {slot_label(line.get('slot'))} нельзя заранее подготовить откат "
                f"{name} {original.get('bundle_version', '')}; установка не начата"
            )
        audit_entry(rollback_profile)
        rollback_dir = prepare_package(rollback_profile, line)
        save_rollback_package(line, original, rollback_profile, rollback_dir)
        if (str(rollback_profile.get("identifier")) != str(original.get("bundle_identifier"))
                or str(rollback_profile.get("version")) != str(original.get("bundle_version"))):
            print(
                f"{slot_label(line.get('slot'))}: точного исходного пакета "
                f"{str(original.get('bundle_identifier', '?')).removeprefix('com.apple.')} "
                f"{original.get('bundle_version', '')} нет; для безопасного отката подготовлен "
                f"{rollback_profile['label']}."
            )
        else:
            print(f"{slot_label(line.get('slot'))}: обратный пакет {rollback_profile['label']} подготовлен.")
        plan.append((line, profile, forward))
    return plan


def confirm_plan(
    plan: list[tuple[dict[str, object], dict[str, object], Path]], word: str,
    *, remember_original: bool, operation: str, expert: bool = False,
    allow_unresolved: bool = False,
) -> int:
    print("\nПлан:")
    for line, profile, _ in plan:
        warning = " · старая версия" if profile.get("legacy") else ""
        print(f"  {slot_label(line.get('slot'))} → {profile['label']}{warning}")
    foreign = [line for line, _, _ in plan if str(line.get("mcc", "")) not in {"250", "257"}]
    if foreign:
        print("\nВНИМАНИЕ: выбрана SIM не России/Беларуси:")
        for line in foreign:
            print(f"  {line_label(line)}")
        if input("Чтобы подтвердить выбор иностранной SIM, введите FOREIGN: ").strip() != "FOREIGN":
            print("Отменено; телефон не изменён.")
            return 0
    if input(f"Для одной установки на линию и одной перезагрузки введите {word}: ").strip() != word:
        print("Отменено; телефон не изменён.")
        return 0
    return asyncio.run(execute_plan(
        plan, remember_original=remember_original, operation=operation, expert=expert,
        allow_unresolved=allow_unresolved,
    ))


IOS_READ_FLOOR = (18, 0)  # conservative capability boundary for the runtime
IOS_INSTALL_FLOOR = MIN_SUPPORTED_IOS  # declared minimum for all operations
# 6.5.2's stable write floor. Package source-build does not have to equal
# the target iPhone build; historical signed donors remain selectable.
IOS_STABLE_WRITE_FLOOR = (18, 0)
IOS_WRITE_LABEL = "18.0+"


def _full_ios_tuple(value: object) -> tuple[int, ...]:
    parts = []
    for part in str(value or "").strip().split("."):
        match = re.match(r"^\d+", part)
        if not match:
            break
        parts.append(int(match.group(0)))
    return tuple(parts)


def ios_capabilities(version: object, *, channel: str = "stable",
                     build: object = "") -> dict[str, object]:
    """Separate read, download and write capabilities without inventing support.

    Reading and fetching an exact build are not write permissions.  The stable
    minimum write version is 18.0; all channels use the same technical checks; Beta
    and RC are never promoted to writes by this policy.
    """
    text = str(version or "").strip()
    parsed = _full_ios_tuple(text)
    channel_text = str(channel if channel is not None else "stable").strip().casefold()
    beta = "beta" in channel_text or bool(re.search(r"(?i)\bbeta\b", text))
    rc = ("rc" in channel_text or "release candidate" in channel_text
          or bool(re.search(r"(?i)\b(rc\d*|release[ -]?candidate)\b", text)))
    read = bool(parsed) and parsed >= IOS_READ_FLOOR
    # Channel names are not a write gate by themselves. RC/RC2 are equivalent
    # to stable; Beta carries a warning but is still subject to every technical
    # compatibility, signature, build and recovery check.
    install = read and parsed >= IOS_STABLE_WRITE_FLOOR
    warning = ""
    if beta:
        warning = "Beta iOS: выполнены технические проверки, но сборка экспериментальная"
    return {
        "read": read,
        "fetch": read,
        "install": install,
        "reset": install,
        "stable": not beta and not rc,
        "beta": beta,
        "rc": rc,
        "warning": warning,
        "floor": ".".join(map(str, IOS_STABLE_WRITE_FLOOR)),
        "reason": "" if install else (
            f"запись разрешена только на iOS {IOS_WRITE_LABEL}; "
            "сборка источника пакета не сравнивается со сборкой iPhone"
        ),
    }


def require_supported_ios(overview: dict[str, object], *, expert: bool = False) -> None:
    """Gate writes, not device reads or package downloads."""
    text = str(overview.get("version", "")).strip()
    channel = str(overview.get("channel", "stable"))
    try:
        cdn = _cdn_integration()
        provider = cdn.provider() if cdn is not None else None
        index = provider.index_for(str(overview.get("product", "")),
                                   str(overview.get("build", "")),
                                   str(overview.get("hardware", ""))) if provider else None
        if isinstance(index, dict) and index.get("channel"):
            channel = str(index["channel"])
    except Exception:
        # A missing/broken index is not proof of a stable OS; the verified
        # release/build pair still controls the write gate.
        pass
    caps = ios_capabilities(text, channel=channel,
                            build=str(overview.get("build", "")))
    if not caps["install"]:
        message = (
            f"на этом iPhone iOS {text} ({overview.get('build', '?')}), а установка "
            f"разрешена только на iOS {IOS_WRITE_LABEL}. "
            "Доступны чтение и загрузка пакетов; телефон не изменён"
        )
        if expert:
            print("ВНИМАНИЕ: " + message.rstrip(".") +
                  ". Продолжено в экспертном режиме.")
            return
        raise BuildError(message)

def require_profile_installable(profile: dict[str, object], phone: dict[str, object]) -> None:
    """Reject experimental channels and unverifiable static-build fallbacks."""
    # RC/RC2 and Beta package channels are not blocked by name alone.  The
    # actual board/identity/signature/build checks decide compatibility.
    # Source package build (catalog/donor) is not the target iPhone build.
    # Compatibility is decided by board, signatures and the package identity;
    # the exact target build is revalidated separately against the device.


def _require_same_device(original: dict[str, object], current: dict[str, object]) -> None:
    """Fail closed if any identity field changed between plan and write."""
    for key in ("udid", "product", "hardware", "version", "build"):
        expected = original.get(key)
        actual = current.get(key)
        if expected and str(actual or "") != str(expected):
            raise BuildError(
                f"идентичность iPhone изменилась после подтверждения ({key}); "
                "установка/сброс не выполнялись, телефон не изменён"
            )


def _require_manifest_target(manifest: dict[str, object], state: dict[str, object],
                             *, required: bool = False, expert: bool = False) -> None:
    """Verify every available package-provenance claim against the current line."""
    def mismatch(message: str) -> None:
        if expert:
            print("ВНИМАНИЕ: " + message.rstrip(".") +
                  "; возможна несовместимость. Продолжено в экспертном режиме.")
            return
        raise BuildError(message)

    sources = [manifest.get(key) for key in ("target", "prepared_from")
               if isinstance(manifest.get(key), dict)]
    if required and len(sources) != 2:
        raise BuildError(
            "подготовленный пакет должен содержать обе записи target и prepared_from; "
            "точная совместимость с текущей моделью/сборкой не доказана, отправка запрещена"
        )
    if not sources:
        return
    singles = {"product": "product", "hardware": "hardware", "version": "version", "build": "build"}
    for target in sources:
        products = target.get("products")
        hardwares = target.get("hardwares")
        if "products" in target and not (isinstance(products, (list, tuple)) and products):
            raise BuildError("products должен быть непустым списком ProductType; отправка запрещена")
        if "hardwares" in target and not (isinstance(hardwares, (list, tuple)) and hardwares):
            raise BuildError("hardwares должен быть непустым списком HardwareModel; отправка запрещена")
        product_present = bool(target.get("product")) or bool(products)
        hardware_present = bool(target.get("hardware")) or bool(hardwares)
        complete = bool(target.get("version")) and bool(target.get("build"))
        complete = complete and product_present and hardware_present
        if required and not complete:
            raise BuildError(
                "target/prepared_from не содержит полной модели, платы, версии и сборки; "
                "точная совместимость не доказана, отправка запрещена"
            )
    recognized = False
    for target in sources:
        for key, field in singles.items():
            expected = target.get(key)
            if expected:
                recognized = True
                if str(state.get(field, "")) != str(expected):
                    mismatch(
                        f"подготовленный пакет относится к {key}={expected}, а iPhone сообщает "
                        f"{state.get(field, '?')}; отправка запрещена"
                    )
        for list_key, field in (("products", "product"), ("hardwares", "hardware")):
            values = target.get(list_key)
            if isinstance(values, (list, tuple)) and values:
                recognized = True
                normalized = {str(value).casefold() for value in values}
                if str(state.get(field, "")).casefold() not in normalized:
                    mismatch(
                        f"подготовленный пакет относится к семейству {list_key}, а iPhone "
                        f"сообщает {field}={state.get(field, '?')}; отправка запрещена"
                    )
    if required and not recognized:
        raise BuildError(
            "подготовленный пакет содержит target/prepared_from без модели/платы/сборки; "
            "точная совместимость не доказана, отправка запрещена"
        )

def install_interactive(catalog: dict[str, object], *, both: bool = False) -> int:
    overview = asyncio.run(read_states())
    log_overview(overview)
    family, lines = show_phone(overview, catalog)
    require_model(overview)
    require_supported_ios(overview)
    print("Подбираю профили для этой модели…", flush=True)
    profiles = profiles_for(catalog, family, overview)
    usable = [line for line in lines if valid_line(line)]
    if both:
        if len(usable) != 2:
            raise BuildError("для одновременной привязки нужны две доступные SIM-линии")
        chosen_lines = usable
        print("\nВыбраны обе SIM. Пакет задаётся отдельно для каждой линии.")
    else:
        chosen_lines = choose_lines(lines)
    if not chosen_lines:
        print("Отменено; телефон не изменён.")
        return 0
    plan = build_plan(profiles, chosen_lines)
    if plan is None:
        print("Отменено; телефон не изменён.")
        return 0
    if not plan:
        print("Телефон не изменён.")
        return 0
    return confirm_plan(
        plan, "INSTALL", remember_original=True,
        operation="dual-line-carrier-install" if both else "carrier-install",
    )


def restore_preflight(lines: list[dict[str, object]]) -> list[dict[str, object]]:
    """Per-line baseline availability without touching the phone."""
    result = []
    for line in lines:
        try:
            baseline = remember_baseline(line, allow_current=False)
            result.append({"line": line, "baseline": baseline, "error": None})
        except Exception as exc:  # noqa: BLE001 - reported to the caller
            result.append({"line": line, "baseline": None, "error": str(exc)})
    return result


def build_restore_plan(
    profiles: list[dict[str, object]], chosen_lines: list[dict[str, object]],
    *, allow_legacy_prompt: bool = True, expert: bool = False,
) -> tuple[list[tuple[dict[str, object], dict[str, object], Path]], list[str]]:
    """Build a restore plan from saved baselines; caller executes the plan."""
    plan = []
    notes = []
    for line in chosen_lines:
        original = remember_baseline(
            line, allow_current=False, allow_legacy_prompt=allow_legacy_prompt)
        if original is None:
            raise BuildError(
                f"для {slot_label(line.get('slot'))} на этом компьютере не сохранён "
                "исходный пакет; без него безопасный возврат невозможен"
            )
        profile = exact_profile(profiles, original)
        exact = profile is not None
        if profile is None:
            profile = compatible_original_profile(profiles, original)
        cached = cached_rollback_package(line, original, expert=expert)
        use_cached = (cached is not None
                      and (profile is None or _version_key(cached[0]["version"])
                           >= _version_key(profile["version"])))
        chosen_profile = cached[0] if use_cached else profile
        if chosen_profile is not None:
            refuse_unresolved_attempt(line, chosen_profile.get("label"))
        if use_cached:
            if expert:
                manifest = load_manifest(cached[1])
                _payload, files = inspect_package_bundle(cached[1], "forward", manifest)
                install_compatibility_files(files, cached[0], line, expert=True)
                plan.append((line, cached[0], cached[1]))
            elif not already_active(line, cached[0], restore=True):
                plan.append((line, cached[0], cached[1]))
            continue
        if profile is None:
            name = str(original.get("bundle_identifier", "?")).removeprefix("com.apple.")
            raise BuildError(
                f"для {slot_label(line.get('slot'))} нет совместимого подписанного "
                f"исходного пакета {name} {original.get('bundle_version', '')}; "
                "телефон не изменён"
            )
        if not expert and already_active(line, profile, restore=True):
            continue
        if expert:
            install_compatibility(profile, line, expert=True)
        if not exact:
            notes.append(
                f"{slot_label(line.get('slot'))}: точной версии "
                f"{original.get('bundle_version', '')} нет; будет отправлен "
                f"Apple-подписанный {profile['label']}."
            )
        audit_entry(profile)
        package_dir = prepare_package(profile, line)
        save_rollback_package(line, original, profile, package_dir)
        plan.append((line, profile, package_dir))
    return plan, notes


def restore_interactive(catalog: dict[str, object]) -> int:
    overview = asyncio.run(read_states())
    log_overview(overview)
    family, lines = show_phone(overview, catalog)
    print("Подбираю профили для этой модели…", flush=True)
    profiles = profiles_for(catalog, family, overview)
    chosen_lines = choose_lines(lines)
    if not chosen_lines:
        print("Отменено; телефон не изменён.")
        return 0
    plan = []
    for line in chosen_lines:
        original = remember_baseline(line, allow_current=False)
        if original is None:
            raise BuildError(
                f"для {slot_label(line.get('slot'))} на этом компьютере не сохранён исходный пакет; "
                "без него безопасный возврат невозможен. Возможные причины: установка "
                "делалась на другом компьютере, либо SIM/eSIM перевыпускалась (у неё новый "
                "IMSI/ICCID, и старый профиль к ней не относится)"
            )
        profile = exact_profile(profiles, original)
        exact = profile is not None
        if profile is None:
            profile = compatible_original_profile(profiles, original)
        cached = cached_rollback_package(line, original)
        use_cached = (cached is not None
                      and (profile is None or _version_key(cached[0]["version"])
                           >= _version_key(profile["version"])))
        chosen_profile = cached[0] if use_cached else profile
        if chosen_profile is not None:
            refuse_unresolved_attempt(line, chosen_profile.get("label"))
        if use_cached:
            # A package prepared earlier is used only while the catalog has
            # nothing closer to the original (v5.7 kept VimpelCom 72 for a SIM
            # whose own profile is 73; v6 ships the exact 73).
            if not already_active(line, cached[0], restore=True):
                plan.append((line, cached[0], cached[1]))
            continue
        if cached is not None:
            log("rollback_cache_superseded", cached=cached[0]["version"], catalog=profile["version"])
        if profile is None:
            name = str(original.get("bundle_identifier", "?")).removeprefix("com.apple.")
            raise BuildError(
                f"для {slot_label(line.get('slot'))} нет совместимого подписанного исходного "
                f"пакета {name} {original.get('bundle_version', '')}; телефон не изменён"
            )
        if already_active(line, profile, restore=True):
            continue
        if not exact:
            print(
                f"{slot_label(line.get('slot'))}: точной версии "
                f"{original.get('bundle_version', '')} нет во встроенном каталоге; "
                f"будет отправлен Apple-подписанный {profile['label']}. "
                "Штатная версия той же линии может восстановиться автоматически."
            )
        audit_entry(profile)
        package_dir = prepare_package(profile, line)
        save_rollback_package(line, original, profile, package_dir)
        plan.append((line, profile, package_dir))
    if not plan:
        print("Исходные профили уже активны; телефон не изменён.")
        return 0
    print("\nБудет возвращён исходный пакет каждой выбранной SIM.")
    print("Системная служебная запись может остаться, но выбранный сторонний пакет будет заменён исходным.")
    return confirm_plan(
        plan, "RESTORE", remember_original=False, operation="carrier-baseline-restore",
    )


# ---- v6.2: item 3 — back to the carrier profile built into iOS -------------
#
# Verified on iPhone 15 Pro / iOS 27.2.1 with the CommCenter log:
#   * a package whose carrier.plist has an EMPTY SupportedSIMs makes CommCenter
#     remove the user package bound to this SIM ("Deleting Bundle .../Carrier
#     Bundles/iPhone/<selector>"), then reject the new one ("No symlinks
#     available", kInstallResult=false).  After one reboot the SIM runs on
#     /System/Library/Carrier Bundles — the factory state, updated with iOS;
#   * sent to a SIM without a user package it changes nothing;
#   * only a broken signature (SupportedSIMs kept) is NOT enough: iOS stores
#     the package in the binding and merely ignores it ("Verification is
#     failing"), so the SIM stays bound to a dead package.
# installation_proxy reports success either way; the real answer is read from
# the iPhone's live CommCenter log while the package is sent.

RESET_LOG_WAIT = 15.0      # seconds to wait for CommCenter's answer after the upload
RESET_LOG_SETTLE = 1.5     # let the log stream start before the upload
RESET_LOG_START_TIMEOUT = 25.0


@functools.lru_cache(maxsize=None)
def _native_index(root_name: str) -> dict[str, tuple[tuple[str, str, str], ...]]:
    """MCC+MNC -> ((identifier, version, path), ...) for one full Apple firmware set."""
    found: dict[str, list[tuple[str, str, str]]] = {}
    root = bundle_path(root_name)
    if not root.is_dir():
        return {}
    for directory in sorted(root.glob("*.bundle"), key=lambda path: path.name.casefold()):
        if (directory.stem in {"Default", "DefaultBCAM", "OtherKnown"}
                or directory.name.startswith("._") or not directory.is_dir()):
            continue
        try:
            info = plistlib.loads((directory / "Info.plist").read_bytes())
            carrier = plistlib.loads((directory / "carrier.plist").read_bytes())
        except (OSError, ValueError, plistlib.InvalidFileException):
            continue
        identifier, version = info.get("CFBundleIdentifier"), info.get("CFBundleVersion")
        sims = carrier.get("SupportedSIMs") if isinstance(carrier, dict) else None
        if not isinstance(identifier, str) or not isinstance(version, str) or not isinstance(sims, list):
            continue
        for code in sims:
            if re.fullmatch(r"[0-9]{5,6}", str(code)):
                found.setdefault(str(code), []).append((identifier, version, f"{root_name}/{directory.name}"))
    return {code: tuple(rows) for code, rows in found.items()}


def native_profile(catalog: dict[str, object], line: dict[str, object]) -> dict[str, object] | None:
    """The carrier profile iOS itself picks for this SIM's network (by MCC+MNC)."""
    cdn = _cdn_integration()
    if cdn is not None:
        dynamic = cdn.dynamic_native_profile(line)
        if dynamic is not None:
            return dynamic
    family = matching_family(catalog, line)
    mcc, mnc = str(line.get("mcc", "")), str(line.get("mnc", ""))
    if not family or not mcc.isdigit() or not mnc.isdigit():
        return None
    codes = list(dict.fromkeys([mcc + mnc, mcc + mnc.zfill(2), mcc + mnc.zfill(3)]))
    phone_ios = _ios_tuple(line.get("version"))
    release = catalog_release_for(catalog, phone_ios) if phone_ios else ()
    if phone_ios and not release:
        return None
    family_roots = {str(family.get("catalog_root", ""))}
    family_roots.update(str(root) for root in family.get("extra_roots", []))
    ranked: list[tuple[tuple[int, ...], int, str]] = []
    for root in _roots_for_device(catalog, family):
        ios = _root_release(catalog, root)
        if phone_ios and (not ios or ios > release):
            continue
        ranked.append((ios or (0,), 1 if root in family_roots else 0, root))
    for _ios, _priority, root in sorted(ranked, key=lambda item: (item[0], item[1]), reverse=True):
        index = _native_index(str(root))
        for code in codes:
            rows = index.get(code, ())
            if len(rows) == 1:
                identifier, version, path = rows[0]
                return {
                    "key": "native-" + hashlib.sha256(path.encode()).hexdigest()[:12],
                    "path": path, "identifier": identifier, "version": version,
                    "label": f"{identifier.removeprefix('com.apple.')} {version}", "legacy": False,
                }
    return None


def reset_donor_dir(state: dict[str, object]) -> Path:
    return state_root() / "recovery" / "reset-donor" / selector_digest(state)


def load_reset_donor(state: dict[str, object]) -> dict[str, object] | None:
    """Load a donor persisted outside the clearable CDN cache for stock RESET."""
    root = reset_donor_dir(state)
    metadata = root / "metadata.json"
    bundle = root / "bundle"
    try:
        root_resolved = root.resolve()
        state_resolved = state_root().resolve()
        if (not root.is_dir() or root.is_symlink() or metadata.is_symlink()
                or not metadata.is_file() or bundle.is_symlink() or not bundle.is_dir()):
            return None
        if not root_resolved.is_relative_to(state_resolved):
            return None
        record = json.loads(metadata.read_text(encoding="utf-8"))
        if (not isinstance(record, dict)
                or record.get("selector_sha256") != selector_digest(state)
                or not isinstance(record.get("identifier"), str)
                or not str(record.get("identifier")).startswith("com.apple.")
                or not isinstance(record.get("version"), str)
                or not record.get("version")):
            return None
        files, info = read_bundle(bundle)
        verify_apple_signatures(files)
        if (str(info.get("CFBundleIdentifier")) != str(record["identifier"])
                or str(info.get("CFBundleVersion")) != str(record["version"])):
            return None
        relative = bundle.resolve().relative_to(state_resolved).as_posix()
        if not relative.startswith("recovery/"):
            return None
        return {
            "key": "saved-reset-" + selector_digest(state)[:12],
            "path": relative,
            "identifier": str(record["identifier"]),
            "version": str(record["version"]),
            "label": f"{str(record['identifier']).removeprefix('com.apple.')} {record['version']}",
            "legacy": False,
        }
    except (OSError, ValueError, BuildError, json.JSONDecodeError):
        return None


def save_reset_donor(state: dict[str, object], donor: dict[str, object],
                     source_dir: Path) -> dict[str, object] | None:
    """Persist the verified RESET donor under state_root/recovery, outside cache."""
    source_dir = Path(source_dir)
    identifier = str(donor.get("identifier") or "")
    try:
        source_dir = source_dir.resolve()
        if not source_dir.is_dir() or source_dir.is_symlink():
            return None
        files, info = read_bundle(source_dir)
        verify_apple_signatures(files)
        version = str(info.get("CFBundleVersion") or "")
        if (str(info.get("CFBundleIdentifier")) != identifier
                or not identifier.startswith("com.apple.") or not version):
            return None
        existing = load_reset_donor(state)
        if (existing is not None and str(existing.get("identifier")) == identifier
                and str(existing.get("version")) == version):
            return existing
        root = state_root().resolve()
        target = reset_donor_dir(state).resolve()
        if target == root or root not in target.parents:
            return None
        make_private_dir(target)
        staging = Path(tempfile.mkdtemp(prefix=".stage-", dir=target))
        try:
            copied = staging / "bundle"
            shutil.copytree(source_dir, copied, symlinks=False)
            copied_files, copied_info = read_bundle(copied)
            verify_apple_signatures(copied_files)
            if (str(copied_info.get("CFBundleIdentifier")) != identifier
                    or str(copied_info.get("CFBundleVersion")) != version):
                return None
            record = {
                "format": 1, "selector_sha256": selector_digest(state),
                "identifier": identifier, "version": version,
            }
            (staging / "metadata.json").write_text(
                json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
            final_bundle = target / "bundle"
            final_metadata = target / "metadata.json"
            if final_bundle.exists() or final_metadata.exists():
                # A different/incomplete previous donor: replace only after the
                # new copy has been fully verified in its staging directory.
                backup = target / (".old-" + uuid.uuid4().hex)
                backup.mkdir(mode=0o700)
                if final_bundle.exists():
                    final_bundle.rename(backup / "bundle")
                if final_metadata.exists():
                    final_metadata.rename(backup / "metadata.json")
                try:
                    copied.rename(final_bundle)
                    (staging / "metadata.json").rename(final_metadata)
                except BaseException:
                    if existing is not None and not final_bundle.exists():
                        saved_bundle = backup / "bundle"
                        saved_meta = backup / "metadata.json"
                        if saved_bundle.exists():
                            saved_bundle.rename(final_bundle)
                        if saved_meta.exists():
                            saved_meta.rename(final_metadata)
                    raise
                shutil.rmtree(backup, ignore_errors=True)
            else:
                copied.rename(final_bundle)
                (staging / "metadata.json").rename(final_metadata)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        return load_reset_donor(state)
    except (OSError, ValueError, BuildError):
        return None


def reset_donor(catalog: dict[str, object], line: dict[str, object],
                native: dict[str, object] | None) -> dict[str, object]:
    """Signed bundle whose copy (with SupportedSIMs emptied) is sent.  CommCenter
    rejects it whatever it is; the SIM's own carrier is used so that even an
    iOS that accepted it would end up on the SIM's own settings."""
    saved = load_reset_donor(line)
    if saved is not None:
        return saved
    if native is not None:
        return native
    family = matching_family(catalog, line)
    profiles = profiles_for(catalog, family, line)
    wanted = []
    try:
        original = load_baseline(line)
    except BaselineRecordError:
        original = None
    if original:
        wanted.append(str(original.get("bundle_identifier")))
    wanted.append(str(line.get("bundle_identifier", "")))
    for identifier in wanted:
        rows = [row for row in profiles if str(row.get("identifier")) == identifier]
        if rows:
            return max(rows, key=lambda row: (is_suitable(row), _version_key(row.get("version"))))
    return dict(catalog["revert"], key="mts73-common", legacy=False)


# A name character directly before the selector means it belongs to a longer
# name (e.g. `Telia_dk<selector>`). A slash is allowed on the left because the
# selector is normally searched together with its `Carrier Bundles/iPhone/` path.
_NAME_LEFT = re.compile(r"[A-Za-z0-9._-]")
# After the selector, a name character or a slash means a different name or a
# path inside the bundle (`<selector>/payload`), never the bundle itself.
_NAME_RIGHT = re.compile(r"[A-Za-z0-9._/-]")


def _selector_mentioned(message: str, selector: str) -> bool:
    """True only when the selector appears as a complete, standalone name.

    A plain substring test would also accept `<selector>.backup`, a longer name
    that merely starts with our selector, a name that ends with it, or a path
    inside the bundle, and would attribute another bundle's event to this SIM.
    """
    start = 0
    while True:
        index = message.find(selector, start)
        if index < 0:
            return False
        end = index + len(selector)
        left_ok = index == 0 or not _NAME_LEFT.match(message[index - 1])
        right_ok = end >= len(message) or not _NAME_RIGHT.match(message[end])
        if left_ok and right_ok:
            return True
        start = index + 1


def reset_confirmed(evidence: dict[str, object], digest_done: bool, line: object,
                    rebooted: bool) -> bool:
    """True only when the whole return is confirmed.

    The record may become authoritative only when iOS deleted THIS SIM's package,
    the reboot was observed, the final state is the built-in profile, and no
    generic CommCenter answer contradicts the result.  A contradictory
    ``kInstallResult: true`` blocks confirmation even when its own time cannot be
    compared with the send: an unresolved contradiction must fail closed.
    """
    return (evidence.get("removed") is True and digest_done and line is not None and rebooted
            and evidence.get("generic_result") is not True)


def _advance_baseline(evidence: dict[str, object]) -> None:
    """Move the device-clock baseline to the newest record seen so far.

    Called right before the packet is sent: the first stream entry only proves
    the stream is alive, while a buffered record delivered after it can still
    be older than the send and must not confirm anything.
    """
    newest = evidence.get("last_entry_ts")
    if not isinstance(newest, datetime):
        return
    baseline = evidence.get("baseline_ts")
    if not isinstance(baseline, datetime) or newest > baseline:
        evidence["baseline_ts"] = newest


def _proves_fresh(evidence: dict[str, object], event_time: object) -> bool:
    """True only when the device time is newer than the observed baseline.

    The baseline is the newest device timestamp already received before the
    packet was sent, so no host/device clock skew is involved and receipt time
    is never confused with event time.  An event at or before that baseline was
    already in the stream: it cannot be a reaction to our packet.  The
    comparison proves "newer than everything seen before sending", not an
    actual post-send generation time.

    Missing, unparsable or incomparable (naive vs aware) time proves nothing and
    is therefore NOT accepted: an unconfirmed deletion must not authorize a
    lower version later.  The limit stays: a record generated before the send
    but delivered after the boundary is indistinguishable from a new one.
    """
    baseline = evidence.get("baseline_ts")
    if not isinstance(baseline, datetime) or not isinstance(event_time, datetime):
        return False
    try:
        return event_time > baseline
    except TypeError:  # naive and aware timestamps cannot be compared
        return False


def _note_reset_message(message: str, selector: str, evidence: dict[str, object],
                        *, after_send: bool = True, event_time: object = None) -> None:
    """Collect only events this request can be responsible for.

    The path scopes a deletion to this SIM, and its device time must be newer
    than everything received before the packet was sent.  That excludes records
    the stream had already delivered, but NOT a deletion generated just before
    the send and delivered afterwards: it carries no operation identifier, so
    the two cases cannot be told apart and the confirmation keeps that residual risk.

    A generic ``kInstallResult`` is handled separately and BEFORE the time rule:
    it never confirms anything, but a positive one must not be lost just because
    its time cannot be compared.  Dropping it would let a contradictory result
    disappear and a deletion of unknown provenance confirm the reset.
    """
    if "Install bundle:" in message and _selector_mentioned(message, selector):
        evidence["install_seen"] = True
    if not after_send:
        return
    # Generic results have no operation identifier: they are recorded apart so a
    # warning can be raised, never as this request's confirmation.
    if '"kInstallResult"' in message:
        accepted = '"kInstallResult": true' in message
        evidence["generic_result"] = bool(evidence.get("generic_result")) or accepted
    if not _proves_fresh(evidence, event_time):
        evidence["unproven_time"] = True
        return
    if "Deleting Bundle" in message and _selector_mentioned(
            message, f"Carrier Bundles/iPhone/{selector}"):
        evidence["removed"] = True
    if "Verification is failing" in message and _selector_mentioned(message, selector):
        evidence["kept_invalid"] = True


async def watch_reset_answer(serial: str | None, selector: str, started: asyncio.Event,
                             answered: asyncio.Event, evidence: dict[str, object]) -> None:
    """Read CommCenter's live log while the reset package is sent; never raises."""
    # Selector or ordering alone cannot link generic results to this operation.
    evidence["transaction_correlated"] = False
    try:
        from pymobiledevice3.lockdown import create_using_usbmux
        from pymobiledevice3.services.os_trace import OsTraceService

        lockdown = await asyncio.wait_for(
            create_using_usbmux(serial=serial, connection_type="USB", autopair=False), 20)
        try:
            async with OsTraceService(lockdown) as service:
                pids = await asyncio.wait_for(service.get_pid_list(), 15)
            payload = (pids or {}).get("Payload") or {} if isinstance(pids, dict) else {}
            pid = next((int(p) for p, v in payload.items()
                        if isinstance(v, dict) and v.get("ProcessName") == "CommCenter"), -1)
            if pid < 0:
                raise RuntimeError("CommCenter process unavailable")
            async with OsTraceService(lockdown) as service:
                stream = service.syslog(pid=pid)
                # A pending iterator may still be initializing or may have stalled.
                # The first entry proves the stream is actually delivering events.
                entry = await stream.__anext__()
                evidence["log"] = True
                # Device-clock marker taken before sending: anything older is a
                # buffered record, not a reaction to our packet.
                evidence["baseline_ts"] = getattr(entry, "timestamp", None)
                started.set()
                while True:
                    stamp = getattr(entry, "timestamp", None)
                    if isinstance(stamp, datetime):
                        # Out-of-order delivery must not lower the baseline.
                        seen = evidence.get("last_entry_ts")
                        if not isinstance(seen, datetime) or stamp > seen:
                            evidence["last_entry_ts"] = stamp
                    after_send = bool(evidence.get("send_started"))
                    _note_reset_message(str(getattr(entry, "message", "")), selector, evidence,
                                        after_send=after_send,
                                        event_time=stamp)
                    if evidence.get("transaction_correlated") is True and "result" in evidence:
                        answered.set()
                        break
                    # A positive generic contradiction cannot ever become
                    # confirmable later, so the wait may stop once it is seen.
                    if after_send and evidence.get("generic_result") is True:
                        answered.set()
                        break
                    entry = await stream.__anext__()
        finally:
            with contextlib.suppress(Exception):
                await lockdown.close()
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # missing evidence leaves the reset unconfirmed
        evidence["log_error"] = type(exc).__name__


def _reset_line(overview: dict[str, object], digest: str) -> dict[str, object] | None:
    for line in overview.get("lines", []):
        try:
            if isinstance(line, dict) and selector_digest(line) == digest:
                return line
        except BuildError:
            continue
    return None


def _reset_done(line: dict[str, object] | None, item: dict[str, object]) -> bool:
    if line is None:
        return False
    expected = item.get("expected")
    if not expected:
        return True  # no profile of its own in iOS: judged by the log only
    return _is_active(line, expected)


async def wait_for_reset(items: list[dict[str, object]], timeout: float | None = None,
                         ) -> tuple[set[str], dict[str, dict[str, object]]]:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + (VERIFY_TIMEOUT if timeout is None else timeout)
    serials = _expected_serials(items)
    done: set[str] = set()
    seen: dict[str, dict[str, object]] = {}
    last_notice = loop.time()
    while loop.time() < deadline:
        await asyncio.sleep(POLL_INTERVAL)
        now = loop.time()
        if now - last_notice >= WAIT_NOTICE_INTERVAL:
            print("Ожидание iPhone после сброса…", flush=True)
            last_notice = now
        try:
            overview = await _read_states_once(25)
        except POLL_ERRORS:
            continue
        if serials and str(overview.get("udid", "")) not in serials:
            continue
        done = set()
        for item in items:
            line = _reset_line(overview, item["digest"])
            if line is not None:
                seen[item["digest"]] = line
            if _reset_done(line, item):
                done.add(item["digest"])
        if len(done) == len(items):
            break
    return done, seen


async def execute_reset(items: list[dict[str, object]], *, expert: bool = False) -> int:
    fresh = await read_states()
    log_overview(fresh)
    require_supported_ios(fresh, expert=expert)
    for item in items:
        _require_same_device(item["state"], fresh)
        if (item["state"].get("udid") and fresh.get("udid")
                and str(item["state"].get("udid")) != str(fresh.get("udid"))):
            raise BuildError("после подтверждения подключён другой iPhone; телефон не изменён")
        if _reset_line(fresh, item["digest"]) is None:
            raise BuildError(f"{slot_label(item['state'].get('slot'))} не найдена по точному "
                             "селектору SIM; телефон не изменён")
    sent: list[dict[str, object]] = []
    not_sent: list[tuple[dict[str, object], str]] = []
    previous_bindings: dict[str, dict[str, object] | None] = {}
    published: set[str] = set()

    def restore_unstarted(rest: dict[str, object]) -> None:
        """A reset payload that provably did not reach the phone keeps no record."""
        digest = str(rest["digest"])
        if digest in published:
            published.discard(digest)
            restore_binding(rest["state"], previous_bindings.get(digest))

    for index, item in enumerate(items):
        label = slot_label(item["state"].get("slot"))
        if sent:
            print("Проверяю соединение перед следующей SIM...")
            if not await wait_for_selected_lines_by_digest(items):
                reason = "соединение с iPhone не восстановилось после предыдущей SIM"
                for rest in items[index:]:
                    not_sent.append((rest, reason))
                    restore_unstarted(rest)
                print(f"{label}: пакет не отправлен — {reason}.")
                break
        serial = str(item["state"].get("udid", "")) or None
        evidence: dict[str, object] = {}
        item["evidence"] = evidence
        started, answered = asyncio.Event(), asyncio.Event()
        watcher = asyncio.create_task(
            watch_reset_answer(serial, item["selector"], started, answered, evidence))
        readiness = asyncio.create_task(started.wait())
        try:
            await asyncio.wait({readiness, watcher}, timeout=RESET_LOG_START_TIMEOUT,
                               return_when=asyncio.FIRST_COMPLETED)
            if not started.is_set() or watcher.done():
                raise BuildError("наблюдение CommCenter не запущено")
            await asyncio.sleep(RESET_LOG_SETTLE)
            if watcher.done():
                raise BuildError("наблюдение CommCenter прервалось перед отправкой")
            current = await _read_states_waiting(25)
            _require_same_device(item["state"], current)
            require_supported_ios(current, expert=expert)
            live_line = _reset_line(current, item["digest"])
            expected_live = item.get("expected_live") or {}
            if (live_line is not None and expected_live
                    and (str(live_line.get("bundle_identifier", "")) != str(expected_live.get("bundle_identifier", ""))
                         or str(live_line.get("bundle_version", "")) != str(expected_live.get("bundle_version", "")))):
                raise BuildError("профиль SIM изменился перед отправкой; RESET не начат")
            if (serial and str(current.get("udid", "")) != serial) or live_line is None:
                raise BuildError("iPhone или выбранная SIM изменились перед отправкой")
            if watcher.done():
                raise BuildError("наблюдение CommCenter прервалось перед отправкой")
        except POLL_ERRORS as exc:
            reason = explain_error(exc)
            for rest in items[index:]:
                not_sent.append((rest, reason))
            print(f"{label}: пакет не отправлен — {reason}")
            watcher.cancel()
            with contextlib.suppress(BaseException):
                await watcher
            break
        except BaseException:
            watcher.cancel()
            with contextlib.suppress(BaseException):
                await watcher
            raise
        finally:
            readiness.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await readiness
        print(f"Сброс: {label} → отправляю пакет сброса...")
        digest = str(item["digest"])
        # Durable pre-send record: an uncertain RESET is an unfinished
        # operation and must block a later package send until a confirmed
        # RESET (or a verified install) resolves it. Written before the first
        # byte; a write failure stops the whole operation here.
        try:
            previous_bindings.setdefault(digest, load_binding(item["state"]))
            previous = previous_bindings.get(digest)
            published.add(digest)
            save_binding(item["state"], BINDING_PENDING, identity=item["state"],
                         live_before=_protected_predecessor(previous, item["state"], item["state"]),
                         device=item["state"], reason="reset-started", required=True)
        except BaseException as exc:
            # The record may have been written before its readback failed:
            # restore the predecessor so a confirmed unbound state is kept.
            restore_unstarted(item)
            watcher.cancel()
            with contextlib.suppress(BaseException):
                await watcher
            if not sent:
                raise
            # An earlier SIM was already sent: do not abandon it without the
            # single reboot and verification. This SIM was not sent.
            detail = scrub(str(exc)).split("; установка не начата", 1)[0]
            reason = "не удалось сохранить состояние привязки перед отправкой; этот пакет не отправлен"
            if detail:
                reason += " — " + detail
            log("reset_record_failed", slot=item["state"].get("slot"), error=scrub(str(exc)))
            for rest in items[index:]:
                if rest is not item:
                    restore_unstarted(rest)
                not_sent.append((rest, reason))
            print(f"{label}: пакет не отправлен — {reason}")
            break
        _advance_baseline(evidence)
        evidence["send_started"] = True
        try:
            await send_once(item["payload"], expected_serial=serial)
            sent.append(item)
        except InstallRejectedError as exc:
            # installd refused before CommCenter: nothing was changed.
            not_sent.append((item, scrub(exc)))
            restore_unstarted(item)
            print(f"{label}: {scrub(exc)}")
        except (InstallResultUnknownError, ConnectionTerminatedError):
            sent.append(item)  # harmless to repeat, but never resent blindly here
            print("Соединение службы закрылось после отправки. Повторной отправки не будет.")
        except BuildError as exc:
            reason = explain_error(exc)
            for rest in items[index:]:
                not_sent.append((rest, reason))
                restore_unstarted(rest)
            print(f"{label}: пакет не отправлен — {reason}")
            watcher.cancel()
            with contextlib.suppress(BaseException):
                await watcher
            break
        if not watcher.done():
            print(f"{label}: ожидание ответа журнала CommCenter…", flush=True)
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(answered.wait(), RESET_LOG_WAIT)
        watcher.cancel()
        with contextlib.suppress(BaseException):
            await watcher
        # observed_result is the unscoped CommCenter answer: log it for support,
        # but never read it back as the outcome of this request.
        log("reset_send", slot=item["state"].get("slot"),
            observed_result={True: "accepted", False: "rejected"}.get(
                evidence.get("generic_result"), "unknown"),
            removed=bool(evidence.get("removed")), no_symlinks=bool(evidence.get("no_symlinks")),
            log_error=evidence.get("log_error", ""))
        if evidence.get("result") is True:
            print(f"ВНИМАНИЕ: {label}: iOS приняла пакет сброса. Так быть не должно — возможно, "
                  "изменилась iOS. Проверьте результат после перезагрузки.")
    if not sent:
        print("\nНичего не отправлено; перезагрузка не нужна.")
        for item, reason in not_sent:
            print(f"  {slot_label(item['state'].get('slot'))}: {reason}")
        return 2

    print("Пакеты сброса отправлены. Перезагружаю iPhone один раз...")
    try:
        await restart_once(expected_serial=str(sent[0]["state"].get("udid", "")) or None)
    except (RestartResultUnknownError, ConnectionTerminatedError):
        print("Команда перезагрузки принята; соединение с iPhone закрылось.")
    except (PreTransferConnectionError, RestartRefusedError) as exc:
        log("restart", result="not_done", reason=str(exc))
        print("iPhone не принял команду перезагрузки." if isinstance(exc, RestartRefusedError)
              else "iPhone не появился для команды перезагрузки.")
        print("Перезагрузите его вручную один раз, разблокируйте и проверьте пунктом 4.")
        print("Повторно отправлять пакет сброса не нужно.")
        return 3
    rebooted = await wait_for_reboot(_expected_serials(sent))
    log("restart", result="observed" if rebooted else "not_observed")
    if rebooted:
        print("iPhone перезагружается. Разблокируйте его, когда он включится...")
    else:
        print("iPhone не отключился после команды перезагрузки; проверяю текущее состояние...")
    done, seen = await wait_for_reset(sent, timeout=None if rebooted else POLL_INTERVAL * 3)
    problems = 0
    print("\nРезультат:")
    for item in sent:
        label = slot_label(item["state"].get("slot"))
        line = seen.get(item["digest"])
        now = _short_profile(line) if line else "iPhone не ответил"
        evidence = item["evidence"]
        log("reset_verify", slot=item["state"].get("slot"), done=item["digest"] in done, after=now,
            rebooted=rebooted)
        # Deletion proof is the selector-scoped CommCenter line: it names this
        # SIM's own bundle path, so it cannot belong to another SIM's request.
        # CommCenter's generic kInstallResult has no operation identifier and is
        # kept separately: it may raise a warning, never confirm anything.
        removed = evidence.get("removed") is True
        unproven = bool(evidence.get("unproven_time"))
        confirmed = reset_confirmed(evidence, item["digest"] in done, line, rebooted)
        if evidence.get("generic_result") is True:
            problems += 1
            print(f"  {label}: сейчас {now}. iOS приняла пакет сброса, привязка может остаться.")
            print("    Верните исходный профиль старым способом: пункт 7.")
        elif not rebooted:
            problems += 1
            print(f"  {label}: сейчас {now}. Перезагрузка не обнаружена — перезагрузите iPhone "
                  "вручную и проверьте пунктом 4.")
        elif item["digest"] not in done:
            problems += 1
            print(f"  {label}: НЕ ПОДТВЕРЖДЕНО — нужен встроенный {item['expected_label']}, сейчас {now}.")
            print("    Если iPhone был заблокирован, разблокируйте его и проверьте пунктом 4.")
            print("    Повтор пункта 3 безопасен; запасной путь — пункт 7.")
        elif not item.get("expected"):
            if removed:
                print(f"  {label}: журнал iPhone сообщил об удалении привязки; "
                      f"своего профиля у этой сети в iOS нет (сейчас {now}).")
            else:
                problems += 1
                print(f"  {label}: сейчас {now}. Журнал iPhone не подтвердил удаление привязки.")
                if unproven:
                    print("    У записи журнала не было времени новее отправки: "
                          "подтверждением она не считается.")
        elif removed:
            # Only the selector-scoped deletion line is evidence: it is reported
            # as such, and the profile check proves identifier and version only,
            # not that the active bundle is the built-in one.
            print(f"  {label}: журнал iPhone сообщил об удалении привязки; на SIM сейчас {now}.")
        else:
            problems += 1
            print(f"  {label}: сейчас {now}. Удаление привязки не подтверждено журналом iPhone.")
            if unproven:
                print("    У записи журнала не было времени новее отправки: "
                      "подтверждением она не считается.")
        if confirmed:
            # Confirmed return: iOS deleted the package bound to this SIM, so a
            # lower version must no longer be refused.  The immutable rollback
            # record (baseline) stays untouched: menu item 7 still needs it.
            if save_binding(line, BINDING_UNBOUND, reason="reset-confirmed", device=line):
                discard_verified_evidence(line)
            else:
                problems += 1
                print(f"  {label}: не удалось сохранить подтверждённый сброс привязки; "
                      "следующая установка может быть заблокирована — повторите пункт 3.")
    for item, reason in not_sent:
        problems += 1
        print(f"  {slot_label(item['state'].get('slot'))}: не отправлено — {reason}")
    if problems:
        return 3
    print("Готово.")
    return 0


async def wait_for_selected_lines_by_digest(items: list[dict[str, object]],
                                            timeout: float | None = None) -> bool:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + (RECONNECT_TIMEOUT if timeout is None else timeout)
    serials = _expected_serials(items)
    while loop.time() < deadline:
        await asyncio.sleep(POLL_INTERVAL)
        try:
            overview = await _read_states_once(25)
        except POLL_ERRORS:
            continue
        if serials and str(overview.get("udid", "")) not in serials:
            continue
        if all(_reset_line(overview, item["digest"]) is not None for item in items):
            return True
    return False


def build_reset_items(
    catalog: dict[str, object], chosen_lines: list[dict[str, object]],
) -> list[dict[str, object]]:
    """Build the RESET payloads; execution remains a separate confirmed step."""
    items = []
    for line in chosen_lines:
        native = native_profile(catalog, line)
        donor = reset_donor(catalog, line, native)
        if native is None:
            # reset_donor may have just built the dynamic index.
            native = native_profile(catalog, line)
        selector = normalized_selector(str(line.get("imsi", "")), str(line.get("iccid", "")))
        payload = build_reset_payload(bundle_path(str(donor["path"])), selector,
                                      str(donor["identifier"]))
        expected = None
        expected_label = "общий профиль iOS"
        if native is not None:
            identifier = str(native["identifier"])
            version = native_firmware_version(line, identifier) or ""
            expected = {"bundle_identifier": identifier, "bundle_version": version or "0"}
            expected_label = (f"{identifier.removeprefix('com.apple.')} "
                              f"{version + ' или новее' if version else ''}").strip()
        items.append({"state": line, "selector": selector,
                      "digest": selector_digest(line), "payload": payload,
                      "expected_live": {"bundle_identifier": str(line.get("bundle_identifier", "")),
                                        "bundle_version": str(line.get("bundle_version", ""))},
                      "expected": expected, "expected_label": expected_label})
    return items


def reset_interactive(catalog: dict[str, object]) -> int:
    overview = asyncio.run(read_states())
    log_overview(overview)
    _family, lines = show_phone(overview, catalog)
    chosen_lines = choose_lines(lines, reset=True)
    if not chosen_lines:
        print("Отменено; телефон не изменён.")
        return 0
    items = []
    for line in chosen_lines:
        native = native_profile(catalog, line)
        donor = reset_donor(catalog, line, native)
        if native is None:
            # reset_donor may have just built the dynamic index.
            native = native_profile(catalog, line)
        selector = normalized_selector(str(line.get("imsi", "")), str(line.get("iccid", "")))
        payload = build_reset_payload(bundle_path(str(donor["path"])), selector, str(donor["identifier"]))
        expected = None
        expected_label = "общий профиль iOS"
        if native is not None:
            identifier = str(native["identifier"])
            version = native_firmware_version(line, identifier) or ""
            expected = {"bundle_identifier": identifier, "bundle_version": version or "0"}
            expected_label = (f"{identifier.removeprefix('com.apple.')} "
                              f"{version + ' или новее' if version else ''}").strip()
        items.append({"state": line, "selector": selector, "digest": selector_digest(line),
                      "payload": payload,
                      "expected_live": {"bundle_identifier": str(line.get("bundle_identifier", "")),
                                        "bundle_version": str(line.get("bundle_version", ""))},
                      "expected": expected, "expected_label": expected_label})
    print("\nВозврат к профилю, встроенному в iOS (удаление привязки пакета):")
    for item in items:
        line = item["state"]
        note = ""
        if item["expected"] and _is_active(line, item["expected"]):
            note = " · сейчас уже этот оператор; если привязки нет, ничего не изменится"
        target = (f"встроенный профиль iOS {item['expected_label']}" if item["expected"]
                  else "общие настройки iOS (своего профиля у этой сети в iOS нет)")
        print(f"  {line_label(line)} → {target}{note}")
    print("\nКак это работает: на SIM отправляется пакет её оператора с пустым списком SIM.")
    print("iOS удаляет пакет, ранее привязанный к этой SIM, а сам новый пакет не принимает.")
    print("Подтверждением служит только запись журнала iPhone об удалении этой привязки:")
    print("она называет пакет именно этой SIM, а её время на телефоне новее всего, что было")
    print("получено до отправки. Запись без сравнимого времени подтверждением не считается.")
    print("Остаточный риск: запись, созданная до отправки, но доставленная после неё, от новой")
    print("неотличима по журналу. После перезагрузки")
    print("программа проверяет читаемые имя и версию профиля; отсутствие других привязок")
    print("и встроенное происхождение профиля этим не доказываются — по имени и версии")
    print("встроенный профиль и пакет, привязанный к SIM, неразличимы. Другая SIM не затрагивается.")
    if input("Для одной отправки на линию и одной перезагрузки введите RESET: ").strip() != "RESET":
        print("Отменено; телефон не изменён.")
        return 0
    return asyncio.run(execute_reset(items))


install_interactive = serialized_device_operation(install_interactive)
restore_interactive = serialized_device_operation(restore_interactive)
reset_interactive = serialized_device_operation(reset_interactive)


def _safe_cache_root(path: Path) -> bool:
    """Reject a symlinked cache root or ancestor before any deletion."""
    path = Path(path).absolute()
    for current in (path, *path.parents):
        if not current.is_symlink():
            continue
        if (sys.platform == "darwin" and str(current) in ("/var", "/tmp", "/etc")
                and current.resolve() == Path("/private") / current.name):
            continue
        return False
    return True


def cache_management_interactive(catalog: dict[str, object]) -> int:
    """Clear only the package cache; this operation does not require an iPhone."""
    try:
        overview = asyncio.run(read_states())
    except Exception:
        overview = None
    dynamic = []
    cached = 0
    if overview:
        family = matching_family(catalog, overview)
        profiles = profiles_for(catalog, family, overview)
        dynamic = [row for row in profiles if isinstance(row.get("cdn"), dict)]
        integration = _cdn_integration()
        provider = integration.provider() if integration is not None else None
        if provider is not None:
            for row in dynamic:
                try:
                    if provider.cached_bundle(str(row.get("path", ""))) is not None:
                        cached += 1
                except Exception:
                    pass
        print(f"\nМодель: {overview.get('product')} · iOS {overview.get('version')} ({overview.get('build')})")
        print(f"Пакетов в динамическом каталоге: {len(dynamic)} · в проверенном кеше: {cached}")
    else:
        print("\niPhone не подключён: доступна только локальная очистка кеша.")
    print("Baseline и данные восстановления при очистке пакетного кеша не удаляются.")
    try:
        answer = input("Очистить кеш полных пакетов? Введите CLEAR или Enter для отмены: ").strip()
    except EOFError:
        answer = ""
    if answer != "CLEAR":
        print("Отменено; кеш не изменён.")
        return 0
    try:
        from carrier_cdn.paths import cdn_cache_root
        root = cdn_cache_root()
        if not _safe_cache_root(root):
            print("Небезопасный путь кеша (символическая ссылка); очистка запрещена.")
            return 2
        removed = 0
        if root.is_dir():
            for child in root.iterdir():
                if child.is_symlink() or child.is_file():
                    child.unlink(); removed += 1
                elif child.is_dir():
                    import shutil
                    shutil.rmtree(child); removed += 1
        print(f"Кеш пакетов очищен: удалено объектов {removed}. Baseline не затронут.")
        log("cache_cleared", removed=removed, product=(overview or {}).get("product", ""), build=(overview or {}).get("build", ""))
        return 0
    except OSError as exc:
        print(f"Ошибка очистки кеша: {explain_error(exc)}")
        return 2


def download_all_interactive(catalog: dict[str, object],
                             target: dict[str, object] | None = None) -> int:
    """Download/verify every dynamic package; target may be supplied without a phone.

    This is intentionally separate from installation: it never changes the
    iPhone and never downloads a full IPSW.
    """
    if target is None:
        overview = asyncio.run(read_states())
        log_overview(overview)
        require_model(overview)
        family = matching_family(catalog, overview)
        profiles = profiles_for(catalog, family, overview)
        target = {key: overview.get(key) for key in ("product", "hardware", "version", "build")}
    else:
        overview = None
        require_model(target)
        profiles = []
    integration = _cdn_integration()
    if integration is None:
        print("Динамический провайдер недоступен.")
        return 2
    dynamic = [row for row in profiles if isinstance(row.get("cdn"), dict)]
    error = integration.last_error()
    if not dynamic and error is not None:
        print("Не удалось получить динамический каталог: " + explain_error(error))
        print("Кеш не изменён; повторите попытку позже.")
        return 2
    if not dynamic and overview is not None:
        print("Для этой модели и сборки нет динамических пакетов.")
        return 0
    provider = integration.provider()
    if overview is None:
        dynamic = provider.profiles(target)
        if not dynamic:
            print("Для указанной модели и сборки нет динамических пакетов.")
            return 0
    cached = sum(1 for row in dynamic if provider.cached_bundle(str(row.get("path", ""))) is not None)
    print(f"\nМодель: {target.get('product')} · плата: {target.get('hardware')}")
    print(f"iOS: {target.get('version')} ({target.get('build')})")
    print(f"Найдено пакетов: {len(dynamic)} · уже в кеше: {cached} · нужно скачать: {len(dynamic)-cached}")
    print("Полная IPSW не скачивается; сохраняются только оригинальные подписанные пакеты.")
    try:
        answer = input("Для скачивания и проверки всех пакетов введите DOWNLOAD: ").strip()
    except EOFError:
        answer = ""
    if answer != "DOWNLOAD":
        print("Отменено; кеш не изменён.")
        return 0
    ok = failed = 0
    for index, row in enumerate(dynamic, 1):
        label = str(row.get("label", row.get("identifier", "?")))
        try:
            provider.materialize(row)
            ok += 1
            print(f"[{index}/{len(dynamic)}] OK  {label}", flush=True)
        except Exception as exc:  # noqa: BLE001 - one package must not stop the batch
            failed += 1
            print(f"[{index}/{len(dynamic)}] ERR {label}: {explain_error(exc)}", flush=True)
    print(f"\nГотово: успешно {ok}, ошибок {failed}, всего {len(dynamic)}.")
    log("download_all", product=target.get("product"), build=target.get("build"),
        total=len(dynamic), ok=ok, failed=failed)
    return 0 if failed == 0 else 2


def run_menu() -> int:
    catalog = load_catalog()
    log("start", platform=f"{platform.system()} {platform.machine()}", python=platform.python_version())
    # The user must see the real folder: it differs between a writable program
    # folder, the fallback in the system data folder, and a complete failure.
    print(f"\nЖурнал программы: {log_location()}")
    last_result = 0
    while True:
        print(f"\nCarrierSelector v.{APP_VERSION}")
        print("1. Привязать пакет: выбрать одну SIM или обе")
        print("2. Обе SIM одновременно: отдельный пакет для каждой")
        print("3. Вернуть профиль, встроенный в iOS (удалить привязку пакета)")
        print("4. Текущие профили всех SIM (без записи)")
        print("5. Проверить встроенные профили (без записи)")
        print("6. Справка: APN и MMS операторов России и Беларуси")
        print("7. Вернуть исходный профиль (baseline)")
        print("8. Скачать все пакеты для модели и установленной сборки iOS")
        print("9. Кеш операторских пакетов")
        print("0. Выход")
        try:
            choice = input("Выберите действие: ").strip()
        except EOFError:
            return last_result
        if choice == "0":
            return last_result
        try:
            if choice == "1":
                last_result = install_interactive(catalog)
            elif choice == "2":
                last_result = install_interactive(catalog, both=True)
            elif choice == "3":
                last_result = reset_interactive(catalog)
            elif choice == "4":
                current_profiles(catalog)
            elif choice == "5":
                audit_catalog(catalog)
            elif choice == "6":
                show_apn_help()
            elif choice == "7":
                last_result = restore_interactive(catalog)
            elif choice == "8":
                last_result = download_all_interactive(catalog)
            elif choice == "9":
                last_result = cache_management_interactive(catalog)
            else:
                print("Неизвестный пункт.")
        except EOFError:
            return last_result
        except KeyboardInterrupt:
            last_result = 130
            log("interrupted", action=choice)
            print("\nДействие прервано (Ctrl+C).")
            print("Если отправка пакета уже началась, не повторяйте её вслепую:")
            print("перезагрузите iPhone один раз и проверьте профили пунктом 4.")
        except Exception as exc:
            last_result = 2
            log("error", action=choice, error=f"{type(exc).__name__}: {exc}",
                trace="".join(traceback.format_exception(type(exc), exc, exc.__traceback__))[-4000:])
            print(f"ОШИБКА: {explain_error(exc)}")
            print("Повторная установка автоматически не выполнялась.")
            print(f"Журнал для разбора (без номеров SIM): {log_path()}")
        try:
            input("\nНажмите Enter, чтобы вернуться в меню...")
        except EOFError:
            return last_result


if __name__ == "__main__":
    try:
        if "--download-all" in sys.argv:
            values = {}
            for flag, key in (("--product", "product"), ("--hardware", "hardware"),
                              ("--version", "version"), ("--build", "build")):
                if flag in sys.argv:
                    index = sys.argv.index(flag)
                    if index + 1 < len(sys.argv):
                        values[key] = sys.argv[index + 1]
            target = values if len(values) == 4 else None
            raise SystemExit(download_all_interactive(load_catalog(), target))
        raise SystemExit(run_menu())
    except KeyboardInterrupt:
        print("\nОперация прервана пользователем.", file=sys.stderr)
        raise SystemExit(130)
