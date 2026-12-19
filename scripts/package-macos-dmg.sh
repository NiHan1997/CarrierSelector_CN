#!/bin/bash
# Build a branded CarrierSelector DMG from a signed .app bundle.
# Usage: scripts/package-macos-dmg.sh <CarrierSelector.app> <out.dmg> ["CarrierSelector 7.1.1"]
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP="${1:?path to CarrierSelector.app}"
OUT="${2:?output dmg}"
VOLNAME="${3:-CarrierSelector 7.1.1}"

[ -d "$APP" ] || { echo "missing app bundle: $APP" >&2; exit 2; }
APP="$(cd "$(dirname "$APP")" && pwd)/$(basename "$APP")"
case "$OUT" in /*) ;; *) OUT="$(pwd)/$OUT" ;; esac
OUT="${OUT%.dmg}.dmg"
mkdir -p "$(dirname "$OUT")"

ASSETS="$ROOT/.github/dmg"
[ -f "$ASSETS/dmg-layout.store" ] && [ -f "$ASSETS/.background.tiff" ] || {
  echo "missing DMG branding assets in $ASSETS" >&2; exit 2;
}

WORK="$(mktemp -d "${TMPDIR:-/tmp}/cs-dmg.XXXXXX")"
MOUNT="$WORK/mnt"
RW="$WORK/CarrierSelector-rw.dmg"
MOUNTED=""
cleanup() {
  if [ -n "$MOUNTED" ]; then
    if hdiutil detach "$MOUNTED" -quiet; then
      MOUNTED=""
    else
      echo "WARNING: DMG still mounted at $MOUNTED; work dir: $WORK" >&2
      return 0
    fi
  fi
  rm -rf "$WORK"
}
trap cleanup EXIT

STAGE="$WORK/stage"
mkdir -p "$STAGE"
ditto "$APP" "$STAGE/CarrierSelector.app"
cp "$ASSETS/dmg-layout.store" "$STAGE/.DS_Store"
cp "$ASSETS/.background.tiff" "$STAGE/.background.tiff"
ln -s /Applications "$STAGE/Applications"
codesign --verify --strict --deep "$STAGE/CarrierSelector.app"

# Strict release hygiene for the staged DMG payload.
/usr/bin/python3 - "$STAGE" "$ROOT" <<'PY'
import sys
from pathlib import Path
stage = Path(sys.argv[1])
root = Path(sys.argv[2])
sys.path.insert(0, str(root / "scripts"))
import release_payload
release_payload.verify_package_clean(stage / "CarrierSelector.app")
for path in stage.rglob("*"):
    if path.is_file() and path.name.startswith("._"):
        raise SystemExit(f"AppleDouble file in DMG stage: {path.relative_to(stage)}")
    if path.is_file() and path.name == ".DS_Store" and path.parent != stage:
        raise SystemExit(f"unexpected .DS_Store in DMG stage: {path.relative_to(stage)}")
core = stage / "CarrierSelector.app/Contents/Resources/engine/core"
release_payload.verify_core_clean(core)
print("DMG staging hygiene OK")
PY

rm -f "$RW" "$OUT"
hdiutil create -srcfolder "$STAGE" -volname "$VOLNAME" -fs HFS+ -format UDRW -ov -quiet "$RW"
hdiutil convert "$RW" -format UDZO -imagekey zlib-level=9 -o "${OUT%.dmg}" -quiet
[ -f "$OUT" ] || { echo "DMG was not created: $OUT" >&2; exit 2; }
hdiutil verify "$OUT" >/dev/null
echo "Built $OUT"
