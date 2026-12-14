#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
: "${CS_PYTHON:?Set CS_PYTHON to the prepared Python 3.14 build venv}"
: "${CS_TCLTK_PREFIX:?Set CS_TCLTK_PREFIX to the verified Tcl/Tk 9.0.5 prefix}"
exec bash tools/run_macos_tk905.sh build_native.py "$@"
