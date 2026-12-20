import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from .errors import DynamicError, IntegrityError


def require(condition: object, message: str) -> None:
    if not condition:
        raise DynamicError(message)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def atomic_write_json(path: Path, value: object, *, mode: int = 0o600) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def read_json(path: Path, *, max_bytes: int = 32 << 20) -> object:
    path = Path(path)
    if not (path.is_file() and not path.is_symlink()):
        raise IntegrityError("JSON path is not a regular file: " + str(path))
    if path.stat().st_size > max_bytes:
        raise IntegrityError("JSON file is too large: " + str(path))
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise IntegrityError("Invalid JSON: " + str(path)) from exc


_DEVICE = re.compile(r"iPhone\d+,\d+")
_BUILD = re.compile(r"\d+[A-Z]\d+[a-z]?")
_VERSION = re.compile(r"\d+(?:\.\d+)*")
_BUNDLE = re.compile(r"[A-Za-z0-9_.+-]+\.bundle")
_BOARD = re.compile(r"[A-Za-z][A-Za-z0-9]{1,31}")


def device_component(value: object) -> str:
    text = str(value)
    require(_DEVICE.fullmatch(text), "Invalid ProductType")
    return text


def build_component(value: object) -> str:
    text = str(value)
    require(_BUILD.fullmatch(text), "Invalid BuildVersion")
    return text


def version_component(value: object) -> str:
    text = str(value)
    require(_VERSION.fullmatch(text), "Invalid CFBundleVersion")
    return text


def bundle_component(value: object) -> str:
    text = str(value)
    require(_BUNDLE.fullmatch(text) and not text.startswith("._"), "Invalid bundle name")
    return text


def board_component(value: object) -> str:
    text = str(value or "").strip()
    require(_BOARD.fullmatch(text), "Invalid HardwareModel")
    return text.casefold().removesuffix("ap")


def safe_child(root: Path, *parts: object) -> Path:
    root = Path(root).resolve()
    candidate = root
    for part in parts:
        text = str(part)
        require(text not in ("", ".", "..") and "/" not in text and "\\" not in text
                and "\x00" not in text, "Unsafe path component")
        candidate = candidate / text
    candidate = candidate.resolve()
    require(root == candidate or root in candidate.parents, "Path escaped root")
    return candidate
