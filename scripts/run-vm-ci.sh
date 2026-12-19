#!/usr/bin/env bash
# Reproducible local CI runner for CarrierSelector (strictly outside engine/core/).
# Runs all cross-platform GitHub CI checks plus 7.1.1 polish / TZ / locale / EN-purity
# / non-root / Xvfb GUI / Desktop release hygiene & self-test matrices inside Docker.
#
# Never modifies engine/core/, release version, Desktop archives, or GitHub/4PDA.
set -euo pipefail

ROOT="${CS_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
PY_IMAGE="${CS_PY_IMAGE:-cs-audit:py313-full}"
AVALONIA_IMAGE="${CS_AVALONIA_IMAGE:-cs-avalonia:arm64}"
OUT_DIR="${CS_OUT_DIR:-/tmp/cs-vm-ci-out}"
PY_BIN="${CS_PY_BIN:-/opt/venv/bin/python3}"
RUN_RELEASES="${CS_RUN_RELEASES:-0}"
RELEASE_BASE="${CS_RELEASE_BASE:-}"
DOCKER_UID="${CS_DOCKER_UID:-1000:1000}"

mkdir -p "$OUT_DIR"

echo "=== CarrierSelector VM CI runner ==="
echo "ROOT=$ROOT"
echo "PY_IMAGE=$PY_IMAGE"
echo "PY_BIN=$PY_BIN"
echo "AVALONIA_IMAGE=$AVALONIA_IMAGE"
echo "DOCKER_UID=$DOCKER_UID"

if ! command -v docker >/dev/null 2>&1; then
  echo "ERROR: docker not found" >&2
  exit 2
fi

run_py() {
  local name="$1"
  shift
  local tz="${CS_TZ:-UTC}"
  local lang="${CS_LANG:-C.UTF-8}"
  echo
  echo "--- [$name] TZ=$tz LC_ALL=$lang ---"
  docker run --rm --network none --user "$DOCKER_UID" \
    -e HOME=/tmp/cs-home \
    -e PYTHONUNBUFFERED=1 \
    -e PYTHONDONTWRITEBYTECODE=1 \
    -e PYTHONUTF8=1 \
    -e PYTHONIOENCODING=utf-8 \
    -e TZ="$tz" \
    -e LC_ALL="$lang" \
    -e LANG="$lang" \
    -v "$ROOT:/work:ro" \
    -w /work \
    "$PY_IMAGE" \
    bash -lc "mkdir -p /tmp/cs-home && PY=$PY_BIN; [ -x \"\$PY\" ] || PY=python3; $*"
}

with_xvfb() {
  echo "Xvfb :99 -screen 0 1380x900x24 -nolisten tcp -ac >/tmp/xvfb.log 2>&1 & XPID=\$!; trap 'kill \$XPID 2>/dev/null || true' EXIT; sleep 0.4; export DISPLAY=:99; $*"
}

# 1. Frozen core policy (GitHub CI job: policy)
run_py "verify_tree" "\$PY engine/core/.github/scripts/verify_tree.py"
run_py "check_test_discovery" "PYTHONPATH=engine/core \$PY -m tools.check_test_discovery engine/core/tests"
run_py "validate_locales_and_en_purity" "\$PY - <<'PY'
import json, re, sys
sys.path.insert(0, 'engine/bridge')
import i18n
errs = i18n.validate_locales()
assert errs == [], f'validate_locales errors: {errs}'
en = json.loads(open('engine/locales/en.json', encoding='utf-8').read())
cyr = re.compile(r'[А-Яа-яЁё]')
hits = {k: v for k, v in en.items() if isinstance(v, str) and cyr.search(v)}
assert hits == {'language.russian': 'Русский'}, f'Unexpected Cyrillic in en.json: {hits}'
print(f'locales OK: {len(en)} keys, en_cyr={hits}')
PY"

# 2. Legacy GUI tests under Xvfb :99
run_py "core_gui_xvfb" "$(with_xvfb "cd engine/core && \$PY -m unittest discover -s . -p 'test_gui_*.py' -v")"

# 3. Timezone x Locale matrix for reboot/downgrade/retry/dedup & adapter tests
for tz in UTC Europe/Moscow America/New_York; do
  for loc in C en_US.UTF-8 ru_RU.UTF-8; do
    CS_TZ="$tz" CS_LANG="$loc" run_py "matrix_reboot_${tz}_${loc}" \
      "if ! locale -a 2>/dev/null | grep -qi \"^\${LC_ALL%%.*}\"; then echo \"LOCALE_FALLBACK: $loc not installed in image\"; export LC_ALL=C.UTF-8 LANG=C.UTF-8; fi; \$PY -m unittest tests/test_reboot_and_downgrade_regressions.py -v"
    CS_TZ="$tz" CS_LANG="$loc" run_py "matrix_adapter_${tz}_${loc}" \
      "if ! locale -a 2>/dev/null | grep -qi \"^\${LC_ALL%%.*}\"; then echo \"LOCALE_FALLBACK: $loc not installed in image\"; export LC_ALL=C.UTF-8 LANG=C.UTF-8; fi; \$PY -m unittest tests/test_adapter.py -v"
  done
done

# 4. Core & bridge regression suites under non-root 1000:1000
run_py "core_rc2_regressions" "$(with_xvfb "cd engine/core && \$PY -m unittest test_rc2_regressions.py -v")"
run_py "core_test_carrier_app" "cd engine/core && \$PY -m unittest tests/test_carrier_app.py -v"
run_py "core_test_v56_e2e" "cd engine/core && \$PY -m unittest tests/test_v56_end_to_end.py -v"
run_py "bridge_v56_ru_data" "\$PY -m unittest tests/test_v56_with_ru_data.py -v"

# 5. Optional release self-test & source hygiene matrix
if [ "$RUN_RELEASES" = "1" ] && [ -n "$RELEASE_BASE" ]; then
  EXPECTED_711_ARM64="613a01d435302dce68d781625ea3f820cce4233222f71dde22a281d5509b5395"
  Z711="$RELEASE_BASE/CarrierSelector 7.1.1/CarrierSelector-7.1.1-Linux-arm64.zip"
  if [ -f "$Z711" ]; then
    ACTUAL=$(sha256sum "$Z711" | awk '{print $1}')
    echo "7.1.1 Linux-arm64 SHA-256: $ACTUAL"
    test "$ACTUAL" = "$EXPECTED_711_ARM64"
  fi

  for ver in 7.1.1 7.1.0 7.0.2; do
    dir="$RELEASE_BASE/CarrierSelector $ver"
    [ -d "$dir" ] || continue
    echo
    echo "=== Release $ver ==="
    (cd "$dir" && sha256sum -c SHA256SUMS.txt)
    z="$dir/CarrierSelector-$ver-Linux-arm64.zip"
    if [ -f "$z" ]; then
      tmp="/tmp/cs-rel-$ver"
      rm -rf "$tmp" && mkdir -p "$tmp"
      python3 - "$z" "$tmp" <<'PY'
import os, sys, zipfile
zpath, dest = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(zpath) as zf:
    for info in zf.infolist():
        out = os.path.join(dest, info.filename)
        if info.is_dir():
            os.makedirs(out, exist_ok=True)
            continue
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with zf.open(info) as src, open(out, "wb") as dst:
            dst.write(src.read())
        mode = (info.external_attr >> 16) & 0o777
        if mode:
            os.chmod(out, mode)
PY
      bin=$(find "$tmp" -maxdepth 3 -type f \( -name CarrierSelector.Avalonia -o -name CarrierSelector \) | head -n 1)
      if [ -n "$bin" ]; then
        chmod +x "$bin"
        if [ "$ver" = "7.0.2" ]; then
          docker run --rm --network none --user "$DOCKER_UID" \
            -e HOME=/tmp/cs-home -v "$tmp:/app:ro" "$AVALONIA_IMAGE" \
            bash -lc "mkdir -p /tmp/cs-home && Xvfb :99 -screen 0 1380x900x24 -nolisten tcp -ac >/tmp/xvfb.log 2>&1 & XPID=\$!; trap 'kill \$XPID 2>/dev/null || true' EXIT; sleep 0.4; export DISPLAY=:99; /app/${bin#$tmp/} --help || true"
          docker run --rm --network none --user "$DOCKER_UID" \
            -e HOME=/tmp/cs-home -v "$tmp:/app:ro" "$AVALONIA_IMAGE" \
            bash -lc "mkdir -p /tmp/cs-home && Xvfb :99 -screen 0 1380x900x24 -nolisten tcp -ac >/tmp/xvfb.log 2>&1 & XPID=\$!; trap 'kill \$XPID 2>/dev/null || true' EXIT; sleep 0.4; export DISPLAY=:99; /app/${bin#$tmp/} --self-test"
        else
          for args in "--self-test --lang en" "--self-test --lang ru" "--self-test --test-scenario ota22h352 --lang en" "--self-test --test-scenario ota22h352 --lang ru"; do
            echo "--- $ver: $args ---"
            docker run --rm --network none --user "$DOCKER_UID" \
              -e HOME=/tmp/cs-home -v "$tmp:/app:ro" "$AVALONIA_IMAGE" \
              bash -lc "mkdir -p /tmp/cs-home && Xvfb :99 -screen 0 1380x900x24 -nolisten tcp -ac >/tmp/xvfb.log 2>&1 & XPID=\$!; trap 'kill \$XPID 2>/dev/null || true' EXIT; sleep 0.4; export DISPLAY=:99; /app/${bin#$tmp/} $args"
          done
        fi
      fi
      rm -rf "$tmp"
    fi
  done
fi

echo
echo "=== VM CI runner DONE ==="
