#!/usr/bin/env bash
# Install only the lab bundle. Run after starting run-lab-wsl.sh. The emulator must be dedicated to testing.
set -euo pipefail
if [[ $# != 3 ]]; then
  echo 'Usage: bash tools/accept-device-wsl.sh LAB.hap NEW_RESULTS_DIR menus.csv' >&2
  exit 2
fi
app="$(cd "$(dirname "$0")/.." && pwd)"
dev="${DEVECO_HOME_WSL:-/mnt/c/Program Files/Huawei/DevEco Studio}"
hdc="$dev/sdk/default/openharmony/toolchains/hdc.exe"
target="${ERP_HARMONY_EMULATOR:-127.0.0.1:5555}"
[[ $target =~ ^127\.0\.0\.1:[0-9]+$ && -x $hdc && -f "$1" && -f "$3" && ! -e "$2" ]] || exit 2
hap=$(realpath "$1")
out=$(realpath -m "$2")
matrix=$(realpath "$3")
[[ $out =~ ^/mnt/[a-z]/.+ && $hap =~ ^/mnt/[a-z]/.+ ]] || { echo 'Use Windows-mounted paths for HAP and results'; exit 2; }
# 模拟器可能和别的项目共用。有设备测试在跑时装包、启动都会盖住对方的页面，造成对方误报失败。
if pgrep -af 'hdc(\.exe)? .*(aa test|[^a-z]install )' >&2; then
  echo 'Another device test is using an emulator. Wait for it to finish.' >&2
  exit 3
fi
export PYTHONDONTWRITEBYTECODE=1
python3 -c 'from PIL import Image'
curl -fsS --max-time 5 --noproxy "*" -i http://127.0.0.1:18084/api/open | grep -i '^x-erp-fixture: harmony-disposable[[:space:]]*$'
"$hdc" -t "$target" fport ls | grep -F "$target" | grep 'tcp:18084 tcp:18084' | grep -F '[Reverse]'
mkdir "$out"
cd "$out"
export ERP_HARMONY_RECEIPT="$out/install.json"
args=(--hdc "$hdc" --target "$target")
python3 -u "$app/tests/installation.py" "${args[@]}" --hap "$hap" --out "$ERP_HARMONY_RECEIPT"
run_harmony_suite() {
  local tag="$1" test="$2"
  shift 2
  python3 -u "$app/tests/$test.py" "${args[@]}" --screens --out "$out/$tag" "$@" | tee "$out/$tag.log"
  python3 "$app/tests/frames.py" "$out/$tag"
}
run_harmony_suite menus device
run_harmony_suite roles device_roles --matrix "$matrix"
run_harmony_suite trade device_trade
run_harmony_suite retail device_retail
run_harmony_suite company device_company
run_harmony_suite recovery device_recovery
run_harmony_suite editor device_editor
python3 -u "$app/tests/cold.py" "${args[@]}" --pixels --samples 50 --out "$out/cold.json"
