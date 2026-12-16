#!/usr/bin/env python3
"""Check, for every iPhone model in the catalog, which profile the app offers.

For each model (product type + board) and every operator in that model's own
firmware set, the offered profile must be either
  * the bundle from the model's own firmware set (same directory, same bytes), or
  * a curated, tested variant (Telia 68, MTN 72, ...) that also carries exact
    settings for this board.
Anything else is reported as a problem.  Also verifies that no offered profile
lacks settings for the board and that every offered profile passes Apple's
signature check.  Exit code 1 if any problem is found.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import carrier_app as c  # noqa: E402
from tools.build_selector_ipcc import read_bundle, verify_apple_signatures  # noqa: E402

SKIP = {"Default", "DefaultBCAM", "OtherKnown"}


def board_has_settings(directory: Path, short: str) -> bool:
    return any(short.casefold() in {b.casefold() for b in p.stem.removeprefix("overrides_").split("_")}
               for p in directory.glob("overrides_*.plist"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ios", help="check the offer for this iOS version (e.g. 27.4)")
    args = parser.parse_args(argv)
    catalog = c.load_catalog()
    base = c.resource_root() / "embedded_catalog"
    problems: list[str] = []
    signature_checked: set[str] = set()
    print(f"{'型号':12} {'主板':8} {'自有套件':14} {'运营商':>5} {'自有固件':>13} {'已校验':>11} "
          f"{'其他':>6} {'固件中不适用此主板':>23}")
    for family in catalog["families"]:
        own_root = family["catalog_root"]
        own_dir = base / own_root
        for product, hardware in zip(family["products"], family["hardwares"]):
            overview = {"product": product, "hardware": hardware}
            if args.ios:
                overview["version"] = args.ios
            matched = c.matching_family(catalog, overview)
            if matched is not family:
                problems.append(f"{product}/{hardware}：未识别为「{family['name']}」")
                continue
            short = c.board_short(hardware)
            offered = {row["identifier"]: row for row in c.offered_profiles(c.profiles_for(catalog, family, overview))}
            if args.ios:
                # Version-aware mode: verify the actually offered set for this
                # model/iOS. The old "own firmware root" comparison below is
                # tied to the 27.2.1 target and would flag a valid global 27.0
                # set as foreign.
                for row in offered.values():
                    if not c.is_suitable(row):
                        problems.append(f"{product}：提供了不适用的 {row['label']}")
                    chosen = c.bundle_path(str(row["path"]))
                    if row["compatibility_score"] == 400 and not board_has_settings(chosen, short) \
                            and not c._supported_devices(chosen):
                        problems.append(f"{product}：{row['label']} 标记为「精确主板配置」，但缺少 {short} 块")
                    if row["path"] not in signature_checked:
                        try:
                            files, _ = read_bundle(chosen)
                            verify_apple_signatures(files)
                        except Exception as exc:
                            problems.append(f"{product}：{row['label']}：Apple 签名校验失败：{exc}")
                        signature_checked.add(row["path"])
                print(f"{product:12} {short:8} {args.ios:14} {len(offered):5}  version-aware")
                continue
            stats = Counter()
            for bundle in sorted(own_dir.glob("*.bundle")):
                if bundle.stem in SKIP:
                    continue
                score, _ = c.profile_compatibility(bundle, overview)
                identifier = __import__("plistlib").loads((bundle / "Info.plist").read_bytes())["CFBundleIdentifier"]
                if score == c.UNSUITABLE_SCORE:
                    stats["unsuitable_in_firmware"] += 1  # Apple shipped no settings for this board here
                    continue
                row = offered.get(identifier)
                if row is None:
                    problems.append(f"{product}：{bundle.name} 存在于固件中，但未提供")
                    continue
                chosen = c.bundle_path(str(row["path"]))
                if chosen == bundle.resolve():
                    stats["own"] += 1
                elif not str(row.get("key", "")).startswith("catalog-"):
                    if row["compatibility_score"] == 400 and not board_has_settings(chosen, short):
                        problems.append(f"{product}：已校验的 {row['label']} 缺少主板 {short} 的配置")
                    stats["curated"] += 1
                else:
                    stats["other"] += 1
                    problems.append(f"{product}：{identifier} 并非取自自有固件，而是取自 {row['path']}")
            for row in offered.values():
                if not c.is_suitable(row):
                    problems.append(f"{product}：提供了不适用的 {row['label']}")
                if row["compatibility_score"] == 400 and not board_has_settings(c.bundle_path(str(row["path"])), short) \
                        and not c._supported_devices(c.bundle_path(str(row["path"]))):
                    problems.append(f"{product}：{row['label']} 标记为「精确主板配置」，但缺少 {short} 块")
                if row["path"] not in signature_checked:
                    try:
                        files, _ = read_bundle(c.bundle_path(str(row["path"])))
                        verify_apple_signatures(files)
                    except Exception as exc:
                        problems.append(f"{product}：{row['label']}：Apple 签名校验失败：{exc}")
                    signature_checked.add(row["path"])
            print(f"{product:12} {short:8} {own_root:14} {len(offered):5} {stats['own']:13} {stats['curated']:11} "
                  f"{stats['other']:6} {stats['unsuitable_in_firmware']:23}")
    print(f"\n已校验所提供配置文件的 Apple 签名数量：{len(signature_checked)}")
    print(f"问题数：{len(problems)}")
    for line in problems[:40]:
        print("   ", line)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
