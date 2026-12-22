#!/usr/bin/env bash
# Run from any directory. Integration tests require an opted-in disposable lab on loopback.
set -euo pipefail
cd "$(dirname "$0")/.."
case "${1:-local}" in
  local|lab) ;;
  *) echo 'Usage: bash tools/verify.sh [local|lab]' >&2; exit 2 ;;
esac
node tools/prepare.mjs lab
node tools/check-build.mjs debug
if node tools/check-build.mjs release >/dev/null 2>&1; then
  echo 'Lab configuration unexpectedly accepted for release' >&2
  exit 1
fi
node --test tests/policy.mjs tests/session.mjs
node --test tests/terminal_errors.mjs
"${ERP_PYTHON:-python3}" tests/check_signing.py
if [[ -n "${HARMONY_SDK:-}" ]]; then
  "${ERP_PYTHON:-python3}" tools/sdk-check.py "$HARMONY_SDK"
fi
if [[ "${1:-local}" == "lab" ]]; then
  : "${ERP_LAB_PORT:?Set the loopback port forwarded to tests/lab.py}"
  export ERP_PYTHON="${ERP_PYTHON:-$PWD/../../.venv-app/bin/python}"
  export ERP_HARMONY_OUT="${ERP_HARMONY_OUT:-$PWD/.stage/results}"
  "$ERP_PYTHON" -c 'import openpyxl'
  node -e 'require("playwright")'
  node tests/integration.mjs
  node tests/roles.mjs
  node tests/concurrent.mjs
  node tests/browser.mjs
  node tests/browser.mjs reconciliation
  node tests/browser.mjs parity
  echo "Reports written under $ERP_HARMONY_OUT"
fi
