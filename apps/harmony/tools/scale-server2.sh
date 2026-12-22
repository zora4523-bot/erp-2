#!/usr/bin/env bash
# Isolated HTTP and workbook limits. No secrets are persisted, no existing database is used.
set -euo pipefail
cd "$(dirname "$0")/../tests"
export LAB_PG_IMAGE="${LAB_PG_IMAGE:-pgvector/pgvector:0.8.6-pg18-trixie}"
export ERP_LAB_PORT="${ERP_LAB_PORT:-18086}"
export PYTHONDONTWRITEBYTECODE=1
[[ "$ERP_LAB_PORT" =~ ^[0-9]+$ ]] && (( ERP_LAB_PORT>=1024 && ERP_LAB_PORT<=65535 )) || exit 2
v="http://127.0.0.1:$ERP_LAB_PORT/api/open"
if curl --noproxy '*' -sm 2 "$v" >/dev/null 2>&1; then echo 'Use a free lab port';exit 1;fi
date -u
python3 -c 'import openpyxl,uvicorn,asyncpg'
python3 -u lab.py --port "$ERP_LAB_PORT" &
lab=$!
trap 'kill -TERM "$lab" 2>/dev/null || :; wait "$lab" || :; date -u' EXIT
for i in {1..100}; do
  kill -0 "$lab"
  if curl --noproxy '*' -sSi -m 2 "$v" 2>/dev/null | grep -iq '^x-erp-fixture: *harmony-disposable'; then break;fi
  sleep 0.5
done
kill -0 "$lab"
curl --noproxy '*' -sSi -m 2 "$v" | grep -iq '^x-erp-fixture: *harmony-disposable'
test_account() {
  ERP_LAB_TEST_PHONE=$(python3 -c 'import secrets;print("18"+str(secrets.randbelow(10**9)).zfill(9))')
  ERP_LAB_TEST_PASSWORD=$(python3 -c 'import secrets;print(secrets.token_hex(12)+"T4")')
  export ERP_LAB_TEST_PHONE ERP_LAB_TEST_PASSWORD
}
test_account
python3 -u volume.py --seed
test_account
python3 -u scale.py --seed
python3 -u extended_scale.py
echo 'PASS isolated workbook limits'
