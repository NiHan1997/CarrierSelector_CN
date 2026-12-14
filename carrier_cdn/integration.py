"""Small adapter used by carrier_app; the embedded catalog stays the fallback."""

import os
from pathlib import Path

from .errors import IndexError as CDNIndexError, IntegrityError
from .provider import DynamicProvider

_PROVIDER = None
_LAST_ERROR: Exception | None = None


def enabled() -> bool:
    return os.environ.get("CARRIER_CDN_DISABLE") != "1"


def last_error() -> Exception | None:
    return _LAST_ERROR


def provider() -> DynamicProvider:
    global _PROVIDER
    if _PROVIDER is None:
        _PROVIDER = DynamicProvider()
    return _PROVIDER


def reset_provider() -> None:
    global _PROVIDER
    _PROVIDER = None


def dynamic_profiles(catalog: dict, overview: dict | None) -> list[dict]:
    global _LAST_ERROR
    if not enabled() or not overview:
        return []
    try:
        result = provider().profiles(overview)
        _LAST_ERROR = None
        return result
    except (IntegrityError, CDNIndexError) as exc:
        # A tampered/wrong index must stop selection, never silently fall back.
        _LAST_ERROR = exc
        raise
    except Exception as exc:
        # Network/unavailable index can fall back to embedded data, but retain
        # the real diagnostic for the caller's log.
        _LAST_ERROR = exc
        return []


def dynamic_bundle(relative: str) -> Path:
    return provider().materialize_virtual(relative)


def cached_bundle(relative: str) -> Path | None:
    return provider().cached_bundle(relative)


def dynamic_native_profile(line: dict) -> dict | None:
    if not enabled():
        return None
    try:
        return provider().native_profile(line)
    except (IntegrityError, CDNIndexError):
        raise
    except Exception:
        return None


def dynamic_native_version(state: dict, identifier: str) -> str | None:
    if not enabled():
        return None
    try:
        return provider().native_version(state, identifier)
    except (IntegrityError, CDNIndexError):
        raise
    except Exception:
        return None
