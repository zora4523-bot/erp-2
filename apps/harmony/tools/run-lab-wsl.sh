#!/usr/bin/env bash
# Start only the disposable service and a reverse mapping on the selected Windows emulator.
# Invoke on test machine 2 in WSL. Keep this in the foreground. Ctrl+C removes this invocation's resources.
set -euo pipefail
root="$(cd "$(dirname "$0")/../../.." && pwd)"
cd "$root"
dev="${DEVECO_HOME_WSL:-/mnt/c/Program Files/Huawei/DevEco Studio}"
hdc="$dev/sdk/default/openharmony/toolchains/hdc.exe"
target="${ERP_HARMONY_EMULATOR:-127.0.0.1:5555}"
[[ $target =~ ^127\.0\.0\.1:[0-9]+$ ]] || { echo "Set ERP_HARMONY_EMULATOR to a local test emulator"; exit 2; }
[[ -x $hdc && -f apps/harmony/tests/lab.py && -d apps/server/erp ]] || { echo "Check DevEco and the staging tree"; exit 1; }
export PYTHONDONTWRITEBYTECODE=1
if [[ -d "$root/deps" ]]; then export PYTHONPATH="$root/deps"; fi
python3 -c 'import sys,asyncpg,uvicorn; assert sys.version_info >= (3,12)'
docker info >/dev/null
target_hdc() { "$hdc" -t "$target" "$@"; }
"$hdc" list targets | tr -d '\r' | grep -Fxq "$target" || { echo "Start the configured emulator first"; exit 1; }
# hdc.exe can append a space before CRLF. Only the single exact model word is accepted.
model=$(target_hdc shell 'param get const.product.model' | tr -d '\r')
[[ $model =~ ^[[:blank:]]*emulator[[:blank:]]*$ ]] || { echo "Use the dedicated HarmonyOS emulator only."; exit 1; }
bundle=com.erp2.harmony.integration.lab
if [[ "${1:-}" == "--start" ]]; then
  if pgrep -af 'hdc(\.exe)? .*aa test' >&2; then echo 'Another device test is using an emulator. Wait for it to finish.' >&2; exit 3; fi
  report=$(target_hdc shell "bm dump -n $bundle")
  if [[ "$report" != *"$bundle"* || "$report" != *'"updateTime"'* ]]; then
    echo "Install the matching debug lab HAP before using --start."
    exit 1
  fi
  unset report
fi
if target_hdc fport ls 2>&1 | grep -q 'tcp:18084'; then
  echo "Lab port forwarding already exists. No existing mapping has been changed."
  exit 1
fi
server=''
owned=0
cleanup_lab() {
  trap - EXIT INT TERM HUP
  if [[ $owned == 1 ]]; then target_hdc fport rm tcp:18084 tcp:18084 || true; fi
  if [[ -n "$server" ]] && kill -0 "$server" 2>/dev/null; then
    kill -TERM "$server" || true
    wait "$server" || true
  fi
}
trap cleanup_lab EXIT
trap 'exit 130' INT TERM HUP
export LAB_PG_IMAGE="${LAB_PG_IMAGE:-pgvector/pgvector:0.8.6-pg18-trixie}"
python3 -u apps/harmony/tests/lab.py &
server=$!
ready=0
for i in {1..100}; do
  kill -0 "$server" 2>/dev/null || { echo 'Fixture stopped before readiness'; exit 1; }
  if curl --noproxy "*" -fsS -m 2 -D - -o /dev/null http://127.0.0.1:18084/api/open 2>/dev/null | tr -d '\r' | grep -qi '^x-erp-fixture: harmony-disposable$'; then
    ready=1
    break
  fi
  sleep 0.4
done
[[ $ready == 1 ]] || { echo "No disposable service found"; exit 1; }
kill -0 "$server" 2>/dev/null
# Windows loopback may become available a little later than WSL.
ready=0
for i in {1..30}; do
  kill -0 "$server" 2>/dev/null || exit 1
  if answer=$(curl.exe --silent --fail --max-time 3 --noproxy "*" -i http://127.0.0.1:18084/api/open) &&
     grep -qi '^x-erp-fixture: harmony-disposable[[:space:]]*$' <<<"$answer" && grep -q '"signup":true' <<<"$answer"; then
    ready=1
    break
  fi
  sleep 0.5
done
[[ $ready == 1 ]] || { echo "Windows cannot reach the lab over loopback"; exit 1; }
result=$(target_hdc rport tcp:18084 tcp:18084)
grep -q 'result:OK' <<<"$result" || { echo "hdc reverse mapping failed"; exit 1; }
owned=1
target_hdc fport ls | grep -F "$target" | grep 'tcp:18084 tcp:18084' | grep -F '[Reverse]'
echo "Disposable lab ready. Only synthetic data. Press Ctrl+C to stop."
if [[ "${1:-}" == "--start" ]]; then
  target_hdc shell aa force-stop "$bundle"
  started=$(target_hdc shell aa start -b "$bundle" -a EntryAbility)
  grep -qi "successfully" <<<"$started" || { echo "The emulator could not start the lab bundle."; exit 1; }
  echo "Started $bundle on $target"
fi
wait "$server"
