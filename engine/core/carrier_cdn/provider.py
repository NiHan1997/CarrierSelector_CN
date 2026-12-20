"""Dynamic provider: metadata first, original signed bundle only on demand."""

import os
from pathlib import Path

from . import index as index_module
from .cache import BundleCache, validate_bundle
from .discovery import canonical_ios_version
from .errors import DynamicError, IndexError, IntegrityError, OfflineCacheMiss
from .paths import cdn_cache_root, cdn_data_root
from .util import require, safe_child, device_component, build_component, board_component


class DynamicProvider:
    def __init__(
        self,
        index_root: Path | None = None,
        bundle_root: Path | None = None,
        cache_root: Path | None = None,
        *,
        offline: bool | None = None,
        fetcher=None,
    ):
        self.index_root = Path(index_root or os.environ.get(
            "CARRIER_CDN_INDEX_ROOT", cdn_data_root() / "indexes"
        ))
        bundle_env = os.environ.get("CARRIER_CDN_BUNDLE_ROOT")
        self.bundle_root = Path(bundle_root or bundle_env) if (bundle_root or bundle_env) else None
        self.cache = BundleCache(Path(cache_root or os.environ.get(
            "CARRIER_CDN_CACHE_ROOT", cdn_cache_root()
        )))
        self.offline = (
            os.environ.get("CARRIER_CDN_OFFLINE") == "1" if offline is None else bool(offline)
        )
        self.fetcher = fetcher
        self._indexes: dict[tuple[str, str, str], dict] = {}
        self._rows: dict[str, dict] = {}

    def _index_path(self, device: str, build: str, hardware: str) -> Path | None:
        device, build, board = device_component(device), build_component(build), board_component(hardware)
        root = self.index_root
        if root.is_file():
            return root if not root.is_symlink() else None
        path = root / f"{device}_{build}_{board}.json"
        return path if path.is_file() and not path.is_symlink() else None

    @staticmethod
    def _check_index(data, device, build, hardware, version=""):
        if (data.get("device") != device or data.get("build") != build
                or data.get("hardware") != board_component(hardware)
                or (version and canonical_ios_version(data.get("ios"))
                    != canonical_ios_version(version))):
            raise IndexError("Dynamic index identity (device/build/board/iOS) mismatch")

    def index_for(self, device: str, build: str, hardware: str) -> dict | None:
        if not device or not build or not hardware:
            return None
        key = (device_component(device), build_component(build), board_component(hardware))
        if key in self._indexes:
            return self._indexes[key]
        path = self._index_path(device, build, hardware)
        if path is None:
            return None
        data = index_module.load_index(path)
        self._check_index(data, device, build, hardware)
        self._indexes[key] = data
        return data

    def ensure_index(self, device: str, build: str, version: str,
                     hardware: str) -> dict | None:
        require(version and hardware, "Exact iOS version and HardwareModel are required")
        version = canonical_ios_version(version)
        require(version, "Invalid iOS version")
        key = (device_component(device), build_component(build), board_component(hardware))
        data = self.index_for(device, build, hardware)
        if data is not None:
            self._check_index(data, device, build, hardware, version)
            return data
        if self.offline:
            return None
        from .ipsw import fetch_index
        from .util import atomic_write_json
        data = fetch_index(device=device, hardware=hardware,
                           build=build, version=version, offline=self.offline)
        self._check_index(data, device, build, hardware, version)
        if self.index_root.is_file():
            raise IndexError("Cannot publish index into fixture file")
        self.index_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        atomic_write_json(self.index_root / f"{device}_{build}_{key[2]}.json", data)
        self._indexes[key] = data
        return data

    def profiles(self, overview: dict) -> list[dict]:
        device = str(overview.get("product", ""))
        build = str(overview.get("build", ""))
        hardware = str(overview.get("hardware", ""))
        if not device.startswith("iPhone") or not build:
            return []
        data = self.ensure_index(device, build, str(overview.get("version", "")), hardware)
        if data is None:
            return []
        # Rows are cheap metadata. Recompute compatibility instead of trusting
        # old disk rows that did not bind their contents to HardwareModel.
        index_path = self._index_path(device, build, hardware)
        rows = index_module.profile_rows(data, overview)
        for row in rows:
            row["cdn"]["index_path"] = str(index_path or "")
            self._rows[row["path"]] = row
        return rows

    def _fixture_bundle(self, cdn: dict) -> Path | None:
        if self.bundle_root is None:
            return None
        candidates = (
            safe_child(self.bundle_root, cdn["device"], cdn["build"], board_component(cdn["hardware"]), cdn["bundle"]),
        )
        for candidate in candidates:
            if candidate.is_dir() and not candidate.is_symlink():
                return candidate
        return None

    def cached_bundle(self, relative: str) -> Path | None:
        """Return an already verified bundle without touching the network."""
        profile = self._rows.get(str(relative))
        if profile is None:
            return None
        cdn = profile.get("cdn")
        if not isinstance(cdn, dict):
            return None
        fixture = self._fixture_bundle(cdn)
        if fixture is not None:
            validate_bundle(fixture, str(profile["identifier"]), str(cdn["version"]))
            return fixture
        try:
            return self.cache.get(str(cdn["device"]), str(cdn["build"]),
                                  str(cdn["version"]), str(cdn["bundle"]),
                                  str(profile["identifier"]), hardware=str(cdn["hardware"]))
        except (OfflineCacheMiss, IntegrityError):
            # A damaged entry is not usable for a preflight; materialize() will
            # invalidate and refetch it online.
            return None

    def materialize(self, row: dict, *, offline: bool | None = None) -> Path:
        cdn = row.get("cdn")
        if not isinstance(cdn, dict):
            raise DynamicError("Profile has no dynamic origin")
        device = str(cdn["device"])
        build = str(cdn["build"])
        bundle_version = str(cdn["version"])
        bundle = str(cdn["bundle"])
        identifier = str(row["identifier"])
        ios_version = str(cdn.get("index_ios") or cdn.get("ios_version") or "")
        require(ios_version, "Dynamic profile has no exact iOS version")
        fixture = self._fixture_bundle(cdn)
        if fixture is not None:
            validate_bundle(fixture, identifier, bundle_version)
            return fixture
        try:
            return self.cache.get(device, build, bundle_version, bundle, identifier, hardware=str(cdn["hardware"]))
        except OfflineCacheMiss:
            if (self.offline if offline is None else offline):
                raise
        except IntegrityError:
            # A corrupted entry is quarantined, then repaired from the signed
            # Apple source.  Offline mode cannot repair it and must fail closed.
            self.cache.invalidate(device, build, bundle_version, bundle, hardware=str(cdn["hardware"]))
            if (self.offline if offline is None else offline):
                raise OfflineCacheMiss("Damaged cache entry cannot be repaired offline") from None
        hardware = str(cdn.get("hardware", ""))
        if self.fetcher is None:
            from .ipsw import fetch_bundle

            self.fetcher = fetch_bundle
        source = self.fetcher(device=device, build=build, version=ios_version,
                              bundle=bundle, identifier=identifier,
                              hardware=hardware,
                              offline=bool(self.offline if offline is None else offline))
        try:
            return self.cache.put(
                Path(source), device, build, bundle_version, bundle, identifier,
                str(cdn.get("source_url", "")), hardware=hardware,
            )
        finally:
            import shutil
            temp_root = Path(source).parent
            if temp_root.name.startswith("cs-cdn-"):
                shutil.rmtree(temp_root, ignore_errors=True)

    def find_update_source_bundle(self, identifier: str, version: str,
                                  overview: dict, *, progress=None,
                                  expert: bool = False) -> Path:
        """Find a verified rollback donor for the reported identity.

        iOS exposes the bundle identifier/version, not a byte digest. Prefer
        unambiguous original packages cached for this exact device and board,
        independent of the iOS release on which they were obtained. Never guess
        between differing contents. If none are cached, retain the previous
        stable release lookup as a fallback.
        """
        from carrier_semantics import bundle_digest
        device = str(overview.get("product", ""))
        hardware = str(overview.get("hardware", ""))
        if not device or not hardware or not overview.get("build"):
            raise DynamicError("Exact device identity is required for update")
        paths = self.cache.find_identities(identifier, version, device=device, hardware=hardware)
        if paths:
            digests = {bundle_digest(path): path for path in paths}
            if len(digests) != 1:
                raise DynamicError(f"Несколько разных подписанных копий {identifier} {version} для этой модели/платы; пакет отката неоднозначен")
            if progress:
                progress(f"Пакет отката {identifier} {version} найден в кеше этой модели и платы")
            return next(iter(digests.values()))
        return self.find_previous_release_bundle(identifier, version, overview,
                                                 progress=progress, expert=expert)

    def find_previous_release_bundle(self, identifier: str, version: str,
                                     overview: dict, *, progress=None,
                                     expert: bool = False) -> Path:
        """Find the current package in the immediately preceding stable iOS.

        UPDATE is an iOS-upgrade operation, not a history scan.  For a stable
        target this is the preceding stable release; for RC/Beta it is the
        latest stable release before the target.  If the package is absent
        there, the caller leaves that SIM unchanged.
        """
        from .discovery import Discovery
        from . import index as index_module
        from carrier_semantics import bundle_digest
        device = str(overview.get("product", ""))
        hardware = str(overview.get("hardware", ""))
        current_build = str(overview.get("build", ""))
        current_version = str(overview.get("version", ""))
        if not device or not hardware or not current_build:
            raise DynamicError("Exact device identity is required for update")

        def vt(value):
            numeric = canonical_ios_version(value)
            return tuple(int(part) for part in numeric.split(".")) if numeric else ()

        target = vt(current_version)
        discovery = Discovery()
        records = discovery.records(discovery.load(offline=self.offline), device)
        stable = [row for row in records
                  if str(row.get("channel")) == "stable"
                  and str(row.get("build")) != current_build
                  and (not target or vt(row.get("version")) < target)]
        if not stable:
            raise DynamicError(f"Предыдущий стабильный релиз не найден для {device} {current_version} ({current_build}); история AppleDB не содержит более старого stable")
        # Discovery.records is newest-first; this is the immediately preceding
        # stable release for this exact device.
        previous = stable[0]
        build = str(previous["build"]); ios = str(previous["version"])
        if progress:
            progress(f"Проверка предыдущего стабильного релиза {ios} ({build})")
        data = self.ensure_index(device, build, ios, hardware)
        if data is None:
            raise DynamicError(f"Индекс предыдущего stable {ios} ({build}) отсутствует; пакет отката {identifier} {version} не найден")
        rows = index_module.profile_rows(data, overview)
        matches = [row for row in rows
                   if str(row.get("identifier")) == identifier
                   and str(row.get("version")) == version
                   and (expert or int(row.get("compatibility_score", 0)) >= 400)]
        if not matches:
            raise DynamicError(f"Пакет {identifier} {version} отсутствует в предыдущем stable {ios} ({build}) для {device}; обновление этой SIM не начато")
        paths = []
        errors = []
        for row in matches:
            try:
                paths.append(self.materialize(row))
            except Exception as exc:
                errors.append(f"{type(exc).__name__}: {str(exc)[:160]}")
        if errors:
            raise DynamicError(f"Проверка пакета {identifier} {version} в stable {ios} ({build}) неполна: " + "; ".join(errors))
        digests = {bundle_digest(path): path for path in paths}
        if len(digests) != 1:
            raise DynamicError(f"Несколько разных копий {identifier} {version} в stable {ios} ({build}): " + ", ".join(sorted(digests))[:300])
        return next(iter(digests.values()))

    def materialize_virtual(self, relative: str) -> Path:
        profile = self._rows.get(str(relative))
        if profile is None:
            parts = str(relative).split("/")
            require(len(parts) == 6 and parts[0] == "cdn",
                    "Invalid dynamic profile path")
            _, device, build, hardware, version, bundle = parts
            data = self.index_for(device, build, hardware)
            if data is None:
                raise IndexError("Dynamic index is unavailable")
            row = data["profiles"].get(bundle)
            if not isinstance(row, dict) or str(row.get("version")) != version:
                raise IndexError("Dynamic profile is not in the index")
            profile = index_module.make_profile(data, bundle, row, {"product": device, "hardware": hardware})
            if profile["path"] != relative:
                raise IndexError("Dynamic profile identity mismatch")
        return self.materialize(profile)

    def native_profile(self, line: dict) -> dict | None:
        data = self.index_for(str(line.get("product", "")), str(line.get("build", "")), str(line.get("hardware", "")))
        if data is None:
            return None
        self._check_index(data, str(line["product"]), str(line["build"]), str(line["hardware"]), str(line.get("version", "")))
        profile = index_module.native_profile(data, line, line)
        if profile is not None:
            profile["cdn"]["index_path"] = str(
                self._index_path(data["device"], data["build"], str(line.get("hardware", ""))) or ""
            )
            self._rows[profile["path"]] = profile
        return profile

    def native_version(self, state: dict, identifier: str) -> str | None:
        data = self.index_for(str(state.get("product", "")), str(state.get("build", "")), str(state.get("hardware", "")))
        if data is None:
            return None
        self._check_index(data, str(state["product"]), str(state["build"]), str(state["hardware"]), str(state.get("version", "")))
        return index_module.native_version(data, identifier)
