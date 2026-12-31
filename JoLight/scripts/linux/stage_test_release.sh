#!/usr/bin/env bash
# SPDX-License-Identifier: EUPL-1.2
# Hardware-free, exact-Git-source Linux test staging. No daemon/output/USB.
set -euo pipefail
export PATH=/usr/local/bin:/usr/bin:/bin
if [[ $# -ne 4 ]]; then
  echo "Usage: $0 SOURCE_REPO EXACT_SHA RELEASE_ROOT PYTHON_BIN" >&2
  exit 2
fi
SOURCE_REPO=$1
REQUEST_SHA=$2
RELEASE_ROOT=$3
PYTHON_BIN=$4
if [[ ! $REQUEST_SHA =~ ^[a-f0-9]{40}$ || $PYTHON_BIN != /* || ! -x $PYTHON_BIN ]]; then
  echo "Require an exact commit SHA and absolute executable Python runtime" >&2
  exit 2
fi
SCRIPT_DIR=$(cd -- "$(dirname -- "$0")" && pwd -P)
# Isolate even the staging driver's imports before the guarded test starts.
exec env -i PATH="$PATH" HOME=/nonexistent LC_ALL=C.UTF-8 \
  "$PYTHON_BIN" -I -B "$SCRIPT_DIR/stage_test_release.py" "$SOURCE_REPO" "$REQUEST_SHA" "$RELEASE_ROOT"
