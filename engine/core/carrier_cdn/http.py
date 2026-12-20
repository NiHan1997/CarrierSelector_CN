"""Strict HTTPS access to the small set of Apple endpoints the provider uses."""

import json
import ssl
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from .errors import DynamicError, IntegrityError, NetworkError
from .util import require

APPLE_HOSTS = {
    "updates.cdn-apple.com",
    "wkms-public.apple.com",
    "fcs-keys-pub-prod.cdn-apple.com",
}
METADATA_HOSTS = {"raw.githubusercontent.com"}
USER_AGENT = "CarrierSelector/7.0"


def _validate(url: str, hosts: set[str], *, query: bool = False) -> None:
    parsed = urlsplit(url)
    require(parsed.scheme == "https", "Only HTTPS is allowed")
    require(parsed.hostname in hosts, "Host is not allowlisted")
    require(not parsed.username and not parsed.password, "Credentials in URL are forbidden")
    require(parsed.port in (None, 443), "Non-standard HTTPS port")
    require(not parsed.fragment, "URL fragment is forbidden")
    if not query:
        require(not parsed.query, "URL query is forbidden")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise DynamicError("Unexpected redirect")


class _AppleRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _validate(newurl, APPLE_HOSTS)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def opener_for(hosts: set[str], *, apple: bool = False):
    context = ssl.create_default_context()
    return urllib.request.build_opener(
        _AppleRedirect() if apple else _NoRedirect(),
        urllib.request.HTTPSHandler(context=context),
    )


def request_json(url: str, *, headers: dict[str, str] | None = None,
                 timeout: int = 60, max_bytes: int = 64 << 20) -> tuple[object, object]:
    _validate(url, METADATA_HOSTS)
    request = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept-Encoding": "identity",
        **(headers or {}),
    })
    try:
        with opener_for(METADATA_HOSTS).open(request, timeout=timeout) as response:
            raw = response.read(max_bytes + 1)
            require(len(raw) <= max_bytes, "Metadata response is too large")
            return json.loads(raw), response.headers
    except urllib.error.HTTPError as exc:
        try:
            exc.close()
        except Exception:
            pass
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise NetworkError("Metadata request failed") from exc
    except (ValueError, json.JSONDecodeError) as exc:
        raise IntegrityError("Metadata response is invalid") from exc


def apple_open(url: str, *, headers: dict[str, str] | None = None, timeout: int = 30):
    _validate(url, APPLE_HOSTS)
    request = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept-Encoding": "identity",
        **(headers or {}),
    })
    return opener_for(APPLE_HOSTS, apple=True).open(request, timeout=timeout)


def apple_read(url: str, *, max_bytes: int, headers: dict[str, str] | None = None,
               timeout: int = 30) -> bytes:
    with apple_open(url, headers=headers, timeout=timeout) as response:
        data = response.read(max_bytes + 1)
    require(len(data) <= max_bytes, "Apple response is too large")
    return data
