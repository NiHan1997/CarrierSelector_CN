import os
import sys
from pathlib import Path

APP_NAME = "CarrierSelector"


def _home() -> Path:
    return Path.home()


def data_root() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or (_home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        base = _home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or (_home() / ".local" / "share"))
    return base / APP_NAME


def cache_root() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or (_home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        base = _home() / "Library" / "Caches"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or (_home() / ".cache"))
    return base / APP_NAME


def cdn_data_root() -> Path:
    return (cache_root() / "catalog") if sys.platform == "darwin" else (data_root() / "cdn")


def cdn_cache_root() -> Path:
    return cache_root() / "cdn"


def ensure_private_dir(path: Path) -> Path:
    path = Path(path)
    if os.name == "nt":
        path.mkdir(parents=True, exist_ok=True)
    else:
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path
