#!/usr/bin/env bash
# Start an isolated, loopback-only acceptance lab. No use of real HDC, account, or database.
set -euo pipefail
cd "$(dirname "$0")/../../.."
root="$PWD"
name="${1:-evidence-$(date -u +%H%M%S)}"
[[ "$name" =~ ^[A-Za-z0-9_-]+$ ]]
export ERP_HARMONY_OUT="${ERP_EVIDENCE_DIR:-$root/apps/harmony/.stage/replays}/$name"
mkdir -p "$(dirname "$ERP_HARMONY_OUT")"
mkdir "$ERP_HARMONY_OUT"
export ERP_HARMONY_OUT="$(realpath "$ERP_HARMONY_OUT")"
out="$ERP_HARMONY_OUT"
export LAB_PG_IMAGE="${LAB_PG_IMAGE:-pgvector/pgvector:0.8.6-pg18-trixie}"
export ERP_LAB_PORT="${ERP_LAB_PORT:-18085}"
export ERP_PYTHON="${ERP_PYTHON:-python3}"
exec > >(tee "$out/result.log") 2>&1
date -u
node -v
"$ERP_PYTHON" -V
step() {
  local task="$1"
  shift
  printf 'START %s %s\n' "$task" "$(date -u +%FT%TZ)"
  "$@" > "$out/$task.log" 2>&1 || { tail -10 "$out/$task.log" |cut -c1-150;exit 1; }
  tail -2 "$out/$task.log" |cut -c1-160
  printf 'OK %s %s\n' "$task" "$(date -u +%FT%TZ)"
}
cd apps/web
step upstream node --test tests/*.mjs
cd ../harmony
step policy node --test tests/policy.mjs tests/session.mjs
step signing "$ERP_PYTHON" tests/check_signing.py
"$ERP_PYTHON" -u tests/lab.py --port "$ERP_LAB_PORT" > "$out/lab.log" 2>&1 &
lab=$!
trap 'kill -TERM "$lab" 2>/dev/null || :; wait "$lab" || :; date -u' EXIT
for i in {1..100}; do
  kill -0 "$lab" || { tail -7 "$out/lab.log"; exit 1; }
  if grep -q 'http://127.0.0.1:' "$out/lab.log" && curl --noproxy '*' -sSi -m 2 "http://127.0.0.1:$ERP_LAB_PORT/api/open" 2>/dev/null | grep -iq '^x-erp-fixture: *harmony-disposable'; then
    break
  fi
  sleep 0.5
done
kill -0 "$lab"
grep -F "http://127.0.0.1:$ERP_LAB_PORT" "$out/lab.log" >/dev/null
step bridge node tests/integration.mjs
step roles node tests/roles.mjs
step concurrent node tests/concurrent.mjs
step browser node tests/browser.mjs
step reconciliation node tests/browser.mjs reconciliation
step parity node tests/browser.mjs parity
echo 'PASS all groups'
